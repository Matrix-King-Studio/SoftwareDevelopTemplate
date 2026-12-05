import axios, { AxiosHeaders, type AxiosError, type AxiosInstance } from 'axios'
import { ApiError, ErrorType } from '@/types/error'
import type { ApiResponse } from '@/types/response'
import { HEADER_KEYS, BUSINESS_CODE } from '@/config/api'
import { cancelManager } from '@/utils/request-cancel'
import { tokenRefreshManager } from '@/utils/token-refresh'
import type { RequestConfig } from './request-config'

/** 将业务码规范化为数字 */
const normalizeBusinessCode = (code?: number | string): number | undefined => {
  if (typeof code === 'number') return code
  if (typeof code === 'string') {
    const n = Number(code)
    return Number.isNaN(n) ? undefined : n
  }
  return undefined
}

/** 判断是否应尝试刷新 Token */
const shouldRefreshToken = (
  config: RequestConfig | undefined,
  enableTokenRefresh: boolean,
  status?: number,
  code?: number | string
): boolean => {
  const normalizedCode = normalizeBusinessCode(code)
  return !!(
    config &&
    enableTokenRefresh &&
    !config.skipTokenRefresh &&
    !config._retryAfterRefresh &&
    (status === BUSINESS_CODE.UNAUTHORIZED || normalizedCode === BUSINESS_CODE.UNAUTHORIZED)
  )
}

/** 构造携带新 Token 的重放配置 */
const buildRetryConfig = (config: RequestConfig, newToken: string): RequestConfig => {
  const headers = new AxiosHeaders(config.headers as Record<string, string>)
  headers.set(HEADER_KEYS.AUTHORIZATION, `Bearer ${newToken}`)

  return {
    ...config,
    headers,
    signal: undefined,
    _retryAfterRefresh: true,
    _skipDedupOnce: true,
    _dedupKey: undefined,
    _dedupController: undefined,
  }
}

export interface HandleResolvedApiErrorParams {
  config?: RequestConfig
  axiosInstance: AxiosInstance
  enableTokenRefresh: boolean
  status?: number
  code?: number | string
  message?: string
  errorType: ErrorType
  originalError?: unknown
  responseData?: unknown
  requestId?: string
}

/** 统一处理已解析的 API 错误（401 刷新重试、403 拒绝等） */
export const handleResolvedApiError = async ({
  config,
  axiosInstance,
  enableTokenRefresh,
  status,
  code,
  message,
  errorType,
  originalError,
  responseData,
  requestId,
}: HandleResolvedApiErrorParams): Promise<unknown> => {
  const normalizedCode = normalizeBusinessCode(code)

  // 401: 先刷新 Token，刷新本身失败才踢回登录页；重放业务请求失败应原样透出业务错误
  if (shouldRefreshToken(config, enableTokenRefresh, status, normalizedCode)) {
    let newToken: string
    try {
      newToken = await tokenRefreshManager.handleRefresh(axiosInstance)
    } catch (refreshError) {
      tokenRefreshManager.redirectToLogin()
      throw new ApiError(
        ErrorType.HTTP_ERROR,
        '登录已过期，请重新登录',
        BUSINESS_CODE.UNAUTHORIZED,
        BUSINESS_CODE.UNAUTHORIZED,
        refreshError,
        undefined,
        requestId
      )
    }

    const retryConfig = buildRetryConfig(config!, newToken)
    return axiosInstance.request(retryConfig)
  }

  // 403: 无权限
  if (status === BUSINESS_CODE.FORBIDDEN || normalizedCode === BUSINESS_CODE.FORBIDDEN) {
    throw new ApiError(
      ErrorType.HTTP_ERROR,
      message || '没有权限访问该资源',
      BUSINESS_CODE.FORBIDDEN,
      BUSINESS_CODE.FORBIDDEN,
      originalError,
      responseData,
      requestId
    )
  }

  throw new ApiError(
    errorType,
    message || (status ? `请求失败 (${status})` : '请求失败'),
    status,
    normalizedCode,
    originalError,
    responseData,
    requestId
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
  error: AxiosError<ApiResponse>,
  axiosInstance: AxiosInstance,
  enableTokenRefresh: boolean
): Promise<unknown> => {
  const config = error.config as RequestConfig | undefined

  // 仅清理属于当前请求控制器的去重登记，防止被取消或被拒绝的请求误删活跃请求
  if (config?._dedupKey) {
    cancelManager.clearByKey(config._dedupKey, config._dedupController)
  }

  // 请求取消
  if (axios.isCancel(error)) {
    throw new ApiError(ErrorType.CANCEL_ERROR, '请求已取消')
  }

  // 网络错误或超时（无 HTTP 响应）
  if (!error.response) {
    if (isTimeoutAxiosError(error)) {
      throw new ApiError(
        ErrorType.TIMEOUT_ERROR,
        '请求超时，请稍后重试',
        undefined,
        undefined,
        error
      )
    }
    throw new ApiError(
      ErrorType.NETWORK_ERROR,
      '网络连接失败，请检查网络设置',
      undefined,
      undefined,
      error
    )
  }

  const { response } = error
  const { status, data } = response
  const responseMessage = typeof data?.message === 'string' ? data.message : undefined
  const headerRequestId = response.headers?.['x-request-id']
  const requestId =
    (typeof data?.requestId === 'string' && data.requestId) ||
    (typeof headerRequestId === 'string' && headerRequestId) ||
    undefined

  return handleResolvedApiError({
    config,
    axiosInstance,
    enableTokenRefresh,
    status,
    code: data?.code,
    message: responseMessage || `请求失败 (${status})`,
    errorType: ErrorType.HTTP_ERROR,
    originalError: error,
    responseData: data?.data,
    requestId,
  })
}
