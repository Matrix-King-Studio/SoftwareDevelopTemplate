import axios, { AxiosHeaders, type AxiosError, type AxiosInstance } from 'axios'
import { ApiError, ErrorType } from '@/types/error'
import type { ApiErrorPayload, ApiResponse } from '@/types/response'
import { HEADER_KEYS, BUSINESS_CODE, ERROR_CODE } from '@/config/api'
import { cancelManager } from '@/utils/request-cancel'
import {
  classifyRefreshError,
  createAuthExpiredError,
  isAuthExpiredError,
  tokenRefreshManager,
} from '@/utils/token-refresh'
import type { RequestConfig } from './request-config'
import { extractRequestId, extractResponseError } from './response-handler'

/** 将业务码规范化为数字 */
const normalizeBusinessCode = (code?: number | string): number | undefined => {
  if (typeof code === 'number') return code
  if (typeof code === 'string') {
    const n = Number(code)
    return Number.isNaN(n) ? undefined : n
  }
  return undefined
}

/** 从请求头提取发送时携带的 Bearer Token，供跨 Tab 刷新互斥时比对是否已被其他标签页更新 */
const extractBearerToken = (config: RequestConfig | undefined): string | undefined => {
  const raw =
    config?.headers instanceof AxiosHeaders
      ? config.headers.get(HEADER_KEYS.AUTHORIZATION)
      : (config?.headers as Record<string, unknown> | undefined)?.[HEADER_KEYS.AUTHORIZATION]
  if (typeof raw !== 'string') return undefined
  return raw.startsWith('Bearer ') ? raw.slice(7).trim() : undefined
}

/**
 * 判断 401 错误是否应尝试静默刷新 Token。
 *
 * - 显式跳过匿名接口（skipAuth）和禁止刷新的请求（skipTokenRefresh）
 * - 当后端返回细分 errorCode 时，仅对 AUTH_TOKEN_EXPIRED 触发刷新；
 *   AUTH_USER_DISABLED / AUTH_TOKEN_INVALID / AUTH_REQUIRED 不应白发刷新请求
 */
const shouldRefreshToken = (
  config: RequestConfig | undefined,
  enableTokenRefresh: boolean,
  status?: number,
  code?: number | string,
  errorCode?: string
): boolean => {
  const normalizedCode = normalizeBusinessCode(code)
  const isUnauthorized =
    status === BUSINESS_CODE.UNAUTHORIZED || normalizedCode === BUSINESS_CODE.UNAUTHORIZED
  if (
    !config ||
    !enableTokenRefresh ||
    config.skipAuth ||
    config.skipTokenRefresh ||
    config._retryAfterRefresh
  ) {
    return false
  }
  if (!isUnauthorized) return false
  if (!errorCode) return true
  return errorCode === ERROR_CODE.AUTH_TOKEN_EXPIRED
}

/** 这些 401 错误表示当前会话已不可恢复（停用/被吊销/无效令牌），应直接清空登录态跳转登录页 */
const isFatalAuthErrorCode = (errorCode?: string): boolean => {
  return (
    errorCode === ERROR_CODE.AUTH_USER_DISABLED ||
    errorCode === ERROR_CODE.AUTH_TOKEN_INVALID ||
    errorCode === ERROR_CODE.AUTH_REFRESH_INVALID
  )
}

/** 构造携带新 Token 的重放配置（保留原调用方 AbortSignal 与路由取消管控） */
const buildRetryConfig = (config: RequestConfig, newToken: string): RequestConfig => {
  const headers = new AxiosHeaders(config.headers as Record<string, string>)
  headers.set(HEADER_KEYS.AUTHORIZATION, `Bearer ${newToken}`)

  return {
    ...config,
    headers,
    signal: config._externalSignal,
    _retryAfterRefresh: true,
    _skipDedupOnce: true,
    _dedupKey: undefined,
    _dedupController: undefined,
    _signalCleanup: undefined,
  }
}

export interface HandleResolvedApiErrorParams {
  config?: RequestConfig
  axiosInstance: AxiosInstance
  enableTokenRefresh: boolean
  status?: number
  code?: number | string
  error?: ApiErrorPayload
  message?: string
  errorType: ErrorType
  originalError?: unknown
  responseData?: unknown
  requestId?: string
}

/** 统一处理已解析的 API 错误（401 精细分流刷新/登出、403 拒绝、保留 errorCode 与 fieldErrors） */
export const handleResolvedApiError = async ({
  config,
  axiosInstance,
  enableTokenRefresh,
  status,
  code,
  error,
  message,
  errorType,
  originalError,
  responseData,
  requestId,
}: HandleResolvedApiErrorParams): Promise<unknown> => {
  const normalizedCode = normalizeBusinessCode(code)
  const errorCode = error?.code

  // 401 且属于 access_token 过期：先静默刷新，刷新本身失败才踢回登录页；重放业务失败原样透出
  if (shouldRefreshToken(config, enableTokenRefresh, status, normalizedCode, errorCode)) {
    let newToken: string
    try {
      newToken = await tokenRefreshManager.handleRefresh(axiosInstance, {
        failedAccessToken: extractBearerToken(config),
        signal: config?._externalSignal,
      })
    } catch (refreshError) {
      if (refreshError instanceof ApiError && refreshError.type === ErrorType.CANCEL_ERROR) {
        throw refreshError
      }
      const normalizedRefreshError = classifyRefreshError(refreshError)
      if (isAuthExpiredError(normalizedRefreshError)) {
        tokenRefreshManager.redirectToLogin('expired')
        throw normalizedRefreshError.requestId || !requestId
          ? normalizedRefreshError
          : createAuthExpiredError(refreshError, requestId)
      }
      // 断网、超时、429 限流或 5xx 临时故障：保留本地令牌，不误踢回登录页
      throw normalizedRefreshError
    }

    if (config?._externalSignal?.aborted) {
      throw new ApiError(ErrorType.CANCEL_ERROR, '请求已取消')
    }

    const retryConfig = buildRetryConfig(config!, newToken)
    return axiosInstance.request(retryConfig)
  }

  // 401 且为不可恢复会话错误（停用/吊销/令牌无效）：直接清空状态并跳转登录，不浪费刷新请求
  if (
    enableTokenRefresh &&
    !config?.skipAuth &&
    !config?.skipTokenRefresh &&
    (status === BUSINESS_CODE.UNAUTHORIZED || normalizedCode === BUSINESS_CODE.UNAUTHORIZED) &&
    isFatalAuthErrorCode(errorCode)
  ) {
    tokenRefreshManager.redirectToLogin('revoked')
    throw new ApiError(
      ErrorType.HTTP_ERROR,
      message || '登录状态已失效，请重新登录',
      BUSINESS_CODE.UNAUTHORIZED,
      BUSINESS_CODE.UNAUTHORIZED,
      originalError,
      responseData,
      requestId,
      error
    )
  }

  // 403: 无权限
  if (status === BUSINESS_CODE.FORBIDDEN || normalizedCode === BUSINESS_CODE.FORBIDDEN) {
    const feedbackMessage = message || '没有权限访问该资源'
    throw new ApiError(
      ErrorType.HTTP_ERROR,
      feedbackMessage,
      BUSINESS_CODE.FORBIDDEN,
      BUSINESS_CODE.FORBIDDEN,
      originalError,
      responseData,
      requestId,
      error ?? { code: ERROR_CODE.PERMISSION_DENIED, detail: feedbackMessage }
    )
  }

  throw new ApiError(
    errorType,
    message || (status ? `请求失败 (${status})` : '请求失败'),
    status,
    normalizedCode,
    originalError,
    responseData,
    requestId,
    error
  )
}

/** 判断是否为超时错误 */
const isTimeoutAxiosError = (error: AxiosError): boolean => {
  return (
    error.code === 'ECONNABORTED' ||
    error.code === 'ETIMEDOUT' ||
    (typeof error.message === 'string' && error.message.toLowerCase().includes('timeout'))
  )
}

/** 处理 axios 错误（网络错误、超时、取消、HTTP 错误等） */
export const handleError = async (
  error: unknown,
  axiosInstance: AxiosInstance,
  enableTokenRefresh: boolean
): Promise<unknown> => {
  // 请求拦截器中已规范化的 ApiError（如排队等待刷新时失败或被取消）直接原样透传，避免误归类为网络错误
  if (error instanceof ApiError) {
    throw error
  }

  const axiosError = error as AxiosError<ApiResponse>
  const config = axiosError.config as RequestConfig | undefined

  config?._signalCleanup?.()
  if (config) {
    delete config._signalCleanup
  }

  // 仅清理属于当前请求控制器的去重登记，防止被取消或被拒绝的请求误删活跃请求
  if (config?._dedupKey) {
    cancelManager.clearByKey(config._dedupKey, config._dedupController)
  }

  // 请求取消
  if (axios.isCancel(axiosError)) {
    throw new ApiError(ErrorType.CANCEL_ERROR, '请求已取消')
  }

  // 网络错误或超时（无 HTTP 响应）
  if (!axiosError.response) {
    if (isTimeoutAxiosError(axiosError)) {
      throw new ApiError(
        ErrorType.TIMEOUT_ERROR,
        '请求超时，请稍后重试',
        undefined,
        undefined,
        axiosError
      )
    }
    throw new ApiError(
      ErrorType.NETWORK_ERROR,
      '网络连接失败，请检查网络设置',
      undefined,
      undefined,
      axiosError
    )
  }

  const { response } = axiosError
  const { status, data } = response
  const responseMessage = typeof data?.message === 'string' ? data.message : undefined
  return handleResolvedApiError({
    config,
    axiosInstance,
    enableTokenRefresh,
    status,
    code: data?.code,
    error: extractResponseError(data),
    message: responseMessage || `请求失败 (${status})`,
    errorType: ErrorType.HTTP_ERROR,
    originalError: axiosError,
    responseData: data?.data,
    requestId: extractRequestId(response),
  })
}
