import type { AxiosRequestConfig } from 'axios'
import type { components } from '@/types/openapi.generated'
import { getRuntimeConfig } from './runtime'

/**
 * 后端 API 请求基础配置
 *
 * baseURL 统一读取已加载的运行时配置。
 * 开发环境使用 Vite 配置；部署环境使用版本绑定的公开 JSON。
 */
export const API_CONFIG: AxiosRequestConfig = {
  baseURL: getRuntimeConfig().apiBaseUrl,
  timeout: 15000,
  // 纯 JWT Bearer 架构默认不携带 Cookie，缩小 Django /admin/ Session 的跨站暴露面
  withCredentials: false,
  headers: {
    'Content-Type': 'application/json',
  },
}

/** 本地存储键名（token 持久化） */
export const STORAGE_KEYS = {
  /** 访问令牌（access token） */
  AUTH_TOKEN: 'auth_token',
  /** 刷新令牌（refresh token） */
  REFRESH_TOKEN: 'refresh_token',
} as const

/** 请求头键名 */
export const HEADER_KEYS = {
  /** 认证头，注入 `Bearer <access_token>` */
  AUTHORIZATION: 'Authorization',
  /** 链路追踪 ID，便于前后端日志关联排查 */
  TRACE_ID: 'X-Trace-Id',
} as const

/**
 * 业务/HTTP 状态码
 *
 * 约定：后端统一响应体 `{ code, message, data }` 中的 code 与 HTTP status 含义对齐。
 */
export const BUSINESS_CODE = {
  SUCCESS: 200,
  BAD_REQUEST: 400,
  UNAUTHORIZED: 401,
  FORBIDDEN: 403,
  NOT_FOUND: 404,
  CONFLICT: 409,
  TOO_MANY_REQUESTS: 429,
  INTERNAL_ERROR: 500,
  SERVICE_UNAVAILABLE: 503,
} as const

/**
 * 语义化业务错误码（与后端 Backend/framework/api/error_codes.py 严格对齐）
 *
 * HTTP 状态码保留在 code 字段，细粒度分流依据 error.code。
 */
export const ERROR_CODE = {
  BAD_REQUEST: 'BAD_REQUEST',
  REQUEST_PARSE_ERROR: 'REQUEST_PARSE_ERROR',
  VALIDATION_ERROR: 'VALIDATION_ERROR',
  PERMISSION_DENIED: 'PERMISSION_DENIED',
  PERMISSION_ROLE_REQUIRED: 'PERMISSION_ROLE_REQUIRED',
  PERMISSION_OWNERSHIP_REQUIRED: 'PERMISSION_OWNERSHIP_REQUIRED',
  NOT_FOUND: 'NOT_FOUND',
  METHOD_NOT_ALLOWED: 'METHOD_NOT_ALLOWED',
  NOT_ACCEPTABLE: 'NOT_ACCEPTABLE',
  CONFLICT: 'CONFLICT',
  UNSUPPORTED_MEDIA_TYPE: 'UNSUPPORTED_MEDIA_TYPE',
  RATE_LIMITED: 'RATE_LIMITED',
  IDEMPOTENCY_KEY_REQUIRED: 'IDEMPOTENCY_KEY_REQUIRED',
  IDEMPOTENCY_KEY_INVALID: 'IDEMPOTENCY_KEY_INVALID',
  IDEMPOTENCY_CONFLICT: 'IDEMPOTENCY_CONFLICT',
  IDEMPOTENCY_KEY_REUSED: 'IDEMPOTENCY_KEY_REUSED',
  FILE_REQUIRED: 'FILE_REQUIRED',
  FILE_EMPTY: 'FILE_EMPTY',
  FILE_TOO_LARGE: 'FILE_TOO_LARGE',
  FILE_TYPE_NOT_ALLOWED: 'FILE_TYPE_NOT_ALLOWED',
  FILE_VALIDATION_ERROR: 'FILE_VALIDATION_ERROR',
  AUTH_REQUIRED: 'AUTH_REQUIRED',
  AUTH_TOKEN_EXPIRED: 'AUTH_TOKEN_EXPIRED',
  AUTH_TOKEN_INVALID: 'AUTH_TOKEN_INVALID',
  AUTH_INVALID_CREDENTIALS: 'AUTH_INVALID_CREDENTIALS',
  AUTH_USER_DISABLED: 'AUTH_USER_DISABLED',
  AUTH_REFRESH_INVALID: 'AUTH_REFRESH_INVALID',
  AUTH_ACCOUNT_LOCKED: 'AUTH_ACCOUNT_LOCKED',
  AUTH_USERNAME_TAKEN: 'AUTH_USERNAME_TAKEN',
  AUTH_PASSWORD_MISMATCH: 'AUTH_PASSWORD_MISMATCH',
  AUTH_PASSWORD_POLICY_VIOLATION: 'AUTH_PASSWORD_POLICY_VIOLATION',
  AUTH_OLD_PASSWORD_INVALID: 'AUTH_OLD_PASSWORD_INVALID',
  AUTH_PASSWORD_UNCHANGED: 'AUTH_PASSWORD_UNCHANGED',
  AUTH_RESET_TOKEN_INVALID: 'AUTH_RESET_TOKEN_INVALID',
  AUTH_RESET_LOCKED: 'AUTH_RESET_LOCKED',
  AUTH_SESSION_NOT_FOUND: 'AUTH_SESSION_NOT_FOUND',
  DATABASE_UNAVAILABLE: 'DATABASE_UNAVAILABLE',
  CACHE_UNAVAILABLE: 'CACHE_UNAVAILABLE',
  SERVICE_UNAVAILABLE: 'SERVICE_UNAVAILABLE',
  INTERNAL_ERROR: 'INTERNAL_ERROR',
} as const satisfies { [Code in ErrorCode]: Code }

export type ErrorCode = components['schemas']['ApiErrorCode']

/** 环境相关开关 */
export const ENV_CONFIG = {
  api: {
    /** 是否启用请求去重（避免短时间内重复请求） */
    enableDedup: true,
    /** 是否启用请求日志（仅开发环境，自动脱敏敏感字段） */
    enableRequestLog: Boolean(import.meta.env?.DEV),
  },
} as const
