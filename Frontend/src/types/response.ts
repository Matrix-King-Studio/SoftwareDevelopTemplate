import type { components } from './openapi.generated'

/** 按字段路径归类的表单校验错误映射（如 { username: ['该用户名已被注册'] }） */
export type FieldErrors = Record<string, string[]>

/** 请求层解析后的错误对象，保留服务端提供的字符串错误码 */
export type ApiErrorPayload = Omit<components['schemas']['ApiErrorInfo'], 'code'> & {
  code: string
}

/**
 * 标准 API 响应格式
 *
 * 后端约定统一返回 `{ code, message, data, requestId }`，错误响应额外包含 `error`：
 * - code：与 HTTP 状态码对齐（2xx 表示成功）
 * - message：提示文案
 * - data：业务数据载荷
 * - error：业务错误码、错误详情和可选的字段校验信息
 */
export interface ApiResponse<T = unknown> {
  code: number
  message: string
  data: T
  requestId?: string
  error?: components['schemas']['ApiErrorInfo']
}

/** 分页查询参数（与后端 StandardPageNumberPagination 查询参数名对齐） */
export interface PaginationParams {
  page?: number
  page_size?: number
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
