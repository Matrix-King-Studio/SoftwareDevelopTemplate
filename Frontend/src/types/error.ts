import type { ApiErrorPayload, FieldErrors } from './response'

/** 错误类型常量 */
export const ErrorType = {
  /** 网络连接失败（无响应） */
  NETWORK_ERROR: 'NETWORK_ERROR',
  /** HTTP 错误（4xx/5xx） */
  HTTP_ERROR: 'HTTP_ERROR',
  /** 业务错误（HTTP 200 但 data.code 非 2xx） */
  BUSINESS_ERROR: 'BUSINESS_ERROR',
  /** 请求超时 */
  TIMEOUT_ERROR: 'TIMEOUT_ERROR',
  /** 请求被取消（去重 / 路由切换） */
  CANCEL_ERROR: 'CANCEL_ERROR',
  /** 未知错误 */
  UNKNOWN_ERROR: 'UNKNOWN_ERROR',
} as const

export type ErrorType = (typeof ErrorType)[keyof typeof ErrorType]

/** 从响应错误对象中安全提取结构化字段校验错误 */
export const extractFieldErrors = (error: unknown): FieldErrors | undefined => {
  if (!error || typeof error !== 'object' || !('fieldErrors' in error)) return undefined
  const raw = error.fieldErrors
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return undefined
  const result: FieldErrors = {}
  for (const [key, value] of Object.entries(raw as Record<string, unknown>)) {
    if (Array.isArray(value)) {
      const messages = value.filter((item): item is string => typeof item === 'string')
      if (messages.length > 0) result[key] = messages
    }
  }
  return Object.keys(result).length > 0 ? result : undefined
}

/**
 * 统一错误类
 *
 * 所有经由 API 层抛出的错误都会被包装成 ApiError，
 * 业务层可通过 `instanceof ApiError`、`errorCode` 与 `fieldErrors` 精确处理。
 */
export class ApiError extends Error {
  /** 错误类型 */
  type: ErrorType
  /** HTTP 状态码 */
  status?: number
  /** HTTP 对齐状态码 */
  code?: number | string
  /** 语义化业务错误码（如 AUTH_TOKEN_EXPIRED / VALIDATION_ERROR） */
  errorCode?: string
  /** 原始错误对象（如 AxiosError） */
  originalError?: unknown
  /** 错误附带的业务数据 */
  data?: unknown
  /** 响应中的结构化错误对象 */
  error?: ApiErrorPayload
  /** 按字段归类的结构化校验错误（便于表单精准高亮回显） */
  fieldErrors?: FieldErrors
  /** 后端返回的请求链路 ID，便于日志关联排查 */
  requestId?: string

  constructor(
    type: ErrorType,
    message: string,
    status?: number,
    code?: number | string,
    originalError?: unknown,
    data?: unknown,
    requestId?: string,
    error?: ApiErrorPayload
  ) {
    super(message)
    this.name = 'ApiError'
    this.type = type
    this.status = status
    this.code = code
    this.errorCode = error?.code
    this.originalError = originalError
    this.data = data
    this.error = error
    this.fieldErrors = error?.fieldErrors
    this.requestId = requestId
  }

  /** 是否为网络错误 */
  isNetworkError(): boolean {
    return this.type === ErrorType.NETWORK_ERROR
  }

  /** 是否为请求超时错误 */
  isTimeoutError(): boolean {
    return this.type === ErrorType.TIMEOUT_ERROR
  }

  /** 是否为业务错误 */
  isBusinessError(): boolean {
    return this.type === ErrorType.BUSINESS_ERROR
  }

  /** 是否为未认证错误（401） */
  isAuthError(): boolean {
    return this.status === 401
  }

  /** 是否为无权限错误（403） */
  isForbiddenError(): boolean {
    return this.status === 403
  }

  /** 判断是否匹配指定业务错误码 */
  hasErrorCode(code: string): boolean {
    return this.errorCode === code
  }

  /** 读取某个表单字段的第一条校验错误 */
  getFieldError(field: string): string | undefined {
    return this.fieldErrors?.[field]?.[0]
  }
}
