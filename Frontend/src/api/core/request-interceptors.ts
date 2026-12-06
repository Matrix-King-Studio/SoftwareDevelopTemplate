import type { AxiosInstance, InternalAxiosRequestConfig, AxiosResponse, AxiosHeaders } from 'axios'
import { ApiError } from '@/types/error'
import { HEADER_KEYS, ENV_CONFIG } from '@/config/api'
import { generateTraceId, isBinaryPayload } from '@/utils/request-helpers'
import { cancelManager } from '@/utils/request-cancel'
import { getToken } from '@/utils/token'
import { tokenRefreshManager } from '@/utils/token-refresh'
import { handleResponse } from './response-handler'
import { handleError, handleResolvedApiError } from './error-handler'
import type { RequestConfig, DedupStrategy } from './request-config'

const WRITE_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])

/** 解析去重策略：读请求默认 cancel-old，写请求默认 reject-new 防止双击造成重复写库 */
const resolveDedupStrategy = (
  enableDedup: boolean | DedupStrategy | undefined,
  method: string | undefined
): DedupStrategy | false => {
  if (enableDedup === false) return false
  if (enableDedup === true || enableDedup === undefined) {
    return WRITE_METHODS.has((method || 'GET').toUpperCase()) ? 'reject-new' : 'cancel-old'
  }
  return enableDedup
}

/** 合并外部传入的 AbortSignal 与去重 AbortController，并返回清理函数避免长生命周期信号内存泄漏 */
const mergeAbortSignals = (
  externalSignal: AbortSignal | undefined,
  dedupController: AbortController
): { signal: AbortSignal; cleanup?: () => void } => {
  if (!externalSignal) return { signal: dedupController.signal }

  if (typeof AbortSignal !== 'undefined' && typeof AbortSignal.any === 'function') {
    return { signal: AbortSignal.any([externalSignal, dedupController.signal]) }
  }

  const merged = new AbortController()
  const onExternalAbort = () => {
    if (!merged.signal.aborted) {
      merged.abort(externalSignal.reason)
    }
  }
  const onDedupAbort = () => {
    if (!merged.signal.aborted) {
      merged.abort(dedupController.signal.reason)
    }
  }

  if (externalSignal.aborted) {
    onExternalAbort()
    return { signal: merged.signal }
  }
  if (dedupController.signal.aborted) {
    onDedupAbort()
    return { signal: merged.signal }
  }

  externalSignal.addEventListener('abort', onExternalAbort, { once: true })
  dedupController.signal.addEventListener('abort', onDedupAbort, { once: true })
  return {
    signal: merged.signal,
    cleanup: () => {
      externalSignal.removeEventListener('abort', onExternalAbort)
      dedupController.signal.removeEventListener('abort', onDedupAbort)
    },
  }
}

/** 敏感字段关键字（大小写不敏感匹配），递归脱敏避免嵌套敏感字段明文输出 */
const SENSITIVE_KEYWORDS = [
  'password',
  'passwd',
  'pwd',
  'code',
  'token',
  'secret',
  'authorization',
  'cookie',
]

const isSensitiveKey = (key: string): boolean => {
  const lowered = key.toLowerCase()
  return SENSITIVE_KEYWORDS.some(keyword => lowered.includes(keyword))
}

/** 对请求数据中的敏感字段做递归脱敏处理 */
const sanitizeData = (data: unknown, depth = 0): unknown => {
  if (!data || typeof data !== 'object' || isBinaryPayload(data) || depth > 5) return data
  if (Array.isArray(data)) {
    return data.map(item => sanitizeData(item, depth + 1))
  }
  const sanitized: Record<string, unknown> = {}
  for (const [key, value] of Object.entries(data as Record<string, unknown>)) {
    sanitized[key] = isSensitiveKey(key) ? '***' : sanitizeData(value, depth + 1)
  }
  return sanitized
}

/** 请求拦截器 */
const requestInterceptor = async (
  config: InternalAxiosRequestConfig
): Promise<InternalAxiosRequestConfig> => {
  const customConfig = config as RequestConfig
  const externalSignal =
    customConfig._externalSignal ??
    (config.signal instanceof AbortSignal ? config.signal : undefined)
  customConfig._externalSignal = externalSignal

  // 仅需要认证的请求等待正在进行的 Token 刷新；skipAuth 匿名接口（登录/注册/重置密码）绝不阻塞
  if (!customConfig.skipTokenRefresh && !customConfig.skipAuth) {
    await tokenRefreshManager.waitForRefreshIfNeeded(externalSignal)
  }

  if (!config.headers) {
    config.headers = {} as AxiosHeaders
  }

  // 上传 FormData 时交由浏览器自动生成带 boundary 的 Content-Type
  if (typeof FormData !== 'undefined' && config.data instanceof FormData) {
    if (typeof config.headers.delete === 'function') {
      config.headers.delete('Content-Type')
    } else {
      delete (config.headers as Record<string, unknown>)['Content-Type']
    }
  }

  // 注入 Trace ID
  if (!customConfig.skipTraceId) {
    config.headers[HEADER_KEYS.TRACE_ID] = generateTraceId()
  }

  // 注入 Token（Bearer 方案）
  if (!customConfig.skipAuth) {
    const token = getToken()
    if (token) {
      config.headers[HEADER_KEYS.AUTHORIZATION] = `Bearer ${token}`
    }
  }

  // 请求去重与路由取消注册：二进制/文件上传跳过自动去重；刷新重放仍纳入路由取消管理
  delete customConfig._dedupKey
  delete customConfig._dedupController
  customConfig._signalCleanup?.()
  delete customConfig._signalCleanup

  const skipDedupConflict = Boolean(customConfig._skipDedupOnce)
  delete customConfig._skipDedupOnce

  const cancelOnRouteChange = customConfig.cancelOnRouteChange ?? true
  const shouldDedup = ENV_CONFIG.api.enableDedup && !isBinaryPayload(config.data)
  const strategy = shouldDedup
    ? skipDedupConflict
      ? 'cancel-old'
      : resolveDedupStrategy(customConfig.enableDedup, config.method)
    : false

  if (strategy) {
    const registration = cancelManager.addPendingRequest(
      config.url || '',
      config.method || 'get',
      config.params,
      strategy,
      config.data,
      cancelOnRouteChange
    )
    if (registration.registered) {
      customConfig._dedupKey = registration.requestKey
      customConfig._dedupController = registration.controller
    }
    const merged = mergeAbortSignals(externalSignal, registration.controller)
    config.signal = merged.signal
    customConfig._signalCleanup = merged.cleanup
  } else if (cancelOnRouteChange) {
    // 禁用去重或二进制/FormData 上传时，仍独立登记路由与登出取消控制器
    const registration = cancelManager.addUniqueRequest(true)
    customConfig._dedupKey = registration.requestKey
    customConfig._dedupController = registration.controller
    const merged = mergeAbortSignals(externalSignal, registration.controller)
    config.signal = merged.signal
    customConfig._signalCleanup = merged.cleanup
  }

  // 开发环境请求日志（敏感字段已递归脱敏）
  if (ENV_CONFIG.api.enableRequestLog) {
    console.warn('[API Request]', {
      method: config.method?.toUpperCase(),
      url: config.url,
      params: sanitizeData(config.params),
      data: sanitizeData(config.data),
    })
  }

  return config
}

/** 响应成功拦截器 */
const responseFulfilledInterceptor = async (
  response: AxiosResponse,
  instance: AxiosInstance,
  enableTokenRefresh: boolean
): Promise<AxiosResponse> => {
  const customConfig = response.config as RequestConfig
  customConfig._signalCleanup?.()
  delete customConfig._signalCleanup

  try {
    return handleResponse(response) as AxiosResponse
  } catch (error) {
    // 业务码非 2xx 时，handleResponse 抛 ApiError，这里交给统一错误处理（如 401 刷新）
    if (error instanceof ApiError) {
      return (await handleResolvedApiError({
        config: customConfig,
        axiosInstance: instance,
        enableTokenRefresh,
        status: error.status,
        code: error.code,
        error: error.error,
        message: error.message,
        errorType: error.type,
        originalError: error.originalError,
        responseData: error.data,
        requestId: error.requestId,
      })) as AxiosResponse
    }
    throw error
  }
}

/** 为指定 axios 实例安装请求/响应拦截器 */
export const setupInterceptors = (instance: AxiosInstance, enableTokenRefresh: boolean): void => {
  instance.interceptors.request.use(requestInterceptor, error => Promise.reject(error))

  instance.interceptors.response.use(
    response => responseFulfilledInterceptor(response, instance, enableTokenRefresh),
    error => handleError(error, instance, enableTokenRefresh)
  )
}
