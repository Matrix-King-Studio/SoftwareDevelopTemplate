import type { AxiosResponse } from 'axios'
import { ApiError, ErrorType, extractFieldErrors } from '@/types/error'
import type { ApiErrorPayload } from '@/types/response'
import { cancelManager } from '@/utils/request-cancel'
import type { RequestConfig } from './request-config'

/** 从响应体或响应头中提取后端链路 ID */
export const extractRequestId = (response: AxiosResponse): string | undefined => {
  const payload = response.data
  if (
    payload &&
    typeof payload === 'object' &&
    typeof payload.requestId === 'string' &&
    payload.requestId
  ) {
    return payload.requestId
  }
  const headerValue = response.headers?.['x-request-id']
  return typeof headerValue === 'string' && headerValue ? headerValue : undefined
}

/** 优先解读 error 对象，兼容灰度期间旧服务的错误响应 */
export const extractResponseError = (payload: unknown): ApiErrorPayload | undefined => {
  if (!payload || typeof payload !== 'object') return undefined
  const response = payload as {
    error?: { code?: unknown; detail?: unknown }
    errorCode?: unknown
    data?: { detail?: unknown }
    message?: unknown
  }
  const nestedCode = response.error?.code
  const hasNestedCode = typeof nestedCode === 'string' && nestedCode.length > 0
  const code = hasNestedCode ? nestedCode : response.errorCode
  if (typeof code !== 'string' || !code) return undefined

  const details = hasNestedCode ? response.error : response.data
  const fallbackMessage = typeof response.message === 'string' ? response.message : ''
  return {
    code,
    detail: typeof details?.detail === 'string' ? details.detail : fallbackMessage,
    fieldErrors: extractFieldErrors(details),
  }
}

/**
 * 处理响应：校验业务码，成功则返回 response.data
 *
 * 约定后端返回 `{ code, message, data, requestId }`，code 在 [200, 300) 之间视为成功；
 * 否则抛出 BUSINESS_ERROR 类型的 ApiError。
 */
export const handleResponse = (response: AxiosResponse): unknown => {
  const config = response.config as RequestConfig

  if (config._dedupKey) {
    cancelManager.clearByKey(config._dedupKey, config._dedupController)
  }

  const { data } = response
  const requestId = extractRequestId(response)

  // 校验业务状态码 data.code（2xx 为成功）
  if (data && typeof data === 'object' && 'code' in data) {
    const code = data.code as number
    const responseMessage =
      typeof (data as { message?: unknown }).message === 'string'
        ? (data as { message: string }).message
        : undefined

    if (code < 200 || code >= 300) {
      throw new ApiError(
        ErrorType.BUSINESS_ERROR,
        responseMessage || '业务错误',
        response.status,
        code,
        undefined,
        data.data,
        requestId,
        extractResponseError(data)
      )
    }
  }

  return data
}
