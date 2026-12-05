import type { AxiosResponse } from 'axios'
import { ApiError, ErrorType } from '@/types/error'
import { cancelManager } from '@/utils/request-cancel'
import type { RequestConfig } from './request-config'

/** 从响应体或响应头中提取后端链路 ID */
const extractRequestId = (response: AxiosResponse): string | undefined => {
  const payload = response.data
  if (payload && typeof payload === 'object' && typeof payload.requestId === 'string') {
    return payload.requestId || undefined
  }
  const headerValue = response.headers?.['x-request-id']
  return typeof headerValue === 'string' && headerValue ? headerValue : undefined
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

    const responseErrorCode =
      typeof (data as { errorCode?: unknown }).errorCode === 'string'
        ? (data as { errorCode: string }).errorCode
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
        responseErrorCode
      )
    }
  }

  return data
}
