/** 按字段路径归类的表单校验错误映射（如 { username: ['该用户名已被注册'] }） */
export type FieldErrors = Record<string, string[]>

/** 标准错误响应中的 data 载荷 */
export interface ApiErrorData {
  detail: string
  fieldErrors?: FieldErrors
  [key: string]: unknown
}

/**
 * 标准 API 响应格式
 *
 * 后端约定统一返回 `{ code, message, data, requestId }`，错误响应额外包含 `errorCode`：
 * - code：与 HTTP 状态码对齐（2xx 表示成功）
 * - errorCode：语义化业务错误码（仅错误响应包含）
 * - message：提示文案
 * - data：业务数据载荷（错误响应包含 detail，校验错误另含 fieldErrors）
 */
export interface ApiResponse<T = unknown> {
  code: number
  errorCode?: string
  message: string
  data: T
  requestId?: string
}

/** 分页查询参数 */
export interface PaginationParams {
  page: number
  pageSize: number
}

/** 分页响应数据（字段命名贴合 Django REST Framework 默认分页） */
export interface PaginationResponse<T> {
  /** 总条数 */
  count: number
  /** 当前页数据列表 */
  results: T[]
  /** 当前页码 */
  page: number
  /** 每页数量 */
  page_size: number
}
