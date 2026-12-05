/**
 * 账户 API 模块。
 *
 * 认证方案为 JWT Bearer + 刷新令牌,接口字段与后端 account 应用保持一致。
 *
 * ⚠️ 认证方案为 JWT Bearer + 刷新令牌，需后端配合：
 *   - 登录 `POST /auth/login/` 返回 data: { access_token, refresh_token, user }
 *   - 注册 `POST /auth/registration/` 返回注册结果
 *   - 当前用户 `GET /auth/user/` 返回 data: UserInfo
 *   - 登出 `POST /auth/logout/`
 *   - 刷新 `POST /auth/token/refresh/`（见 utils/token-refresh.ts）
 *
 * 若后端认证路径或字段发生变化,需要同步调整本模块与 `utils/token-refresh.ts`。
 */

import { request } from '@/api/instance'
import type { ApiResponse } from '@/types/response'
import type {
  AuthTokens,
  ChangePasswordParams,
  LoginParams,
  PasswordResetConfirmParams,
  PasswordResetRequestParams,
  RegisterParams,
  SessionInfo,
  UserInfo,
} from '@/types/auth'

/**
 * 用户登录
 *
 * @param data - 登录参数（用户名 + 密码）
 * @returns 令牌与用户信息
 */
export function login(data: LoginParams) {
  return request.post<ApiResponse<AuthTokens>>('/auth/login/', data, {
    // 登录接口为匿名接口，无需注入旧 token
    skipAuth: true,
  })
}

/**
 * 用户注册
 *
 * @param data - 注册参数
 * @returns 注册结果
 */
export function register(data: RegisterParams) {
  return request.post<ApiResponse<unknown>>('/auth/registration/', data, {
    skipAuth: true,
  })
}

/**
 * 获取当前登录用户信息
 *
 * @returns 当前用户资料
 */
export function getCurrentUser() {
  return request.get<ApiResponse<UserInfo>>('/auth/user/')
}

/**
 * 用户登出
 *
 * @returns 登出结果
 */
export function logout(options?: { all_devices?: boolean }) {
  return request.post<ApiResponse<null>>('/auth/logout/', options)
}

/**
 * 修改当前用户密码（成功后后端签发新令牌对并吊销旧会话）
 *
 * @param data - 原密码与新密码
 * @returns 新的令牌对与用户信息
 */
export function changePassword(data: ChangePasswordParams) {
  return request.post<ApiResponse<AuthTokens>>('/auth/password/change/', data)
}

/** 申请密码重置（发送一次性重置令牌） */
export function requestPasswordReset(data: PasswordResetRequestParams) {
  return request.post<ApiResponse<null>>('/auth/password/reset/request/', data, {
    skipAuth: true,
  })
}

/** 确认重置密码 */
export function confirmPasswordReset(data: PasswordResetConfirmParams) {
  return request.post<ApiResponse<null>>('/auth/password/reset/confirm/', data, {
    skipAuth: true,
  })
}

/** 查询当前账号所有在线设备会话 */
export function listSessions() {
  return request.get<ApiResponse<SessionInfo[]>>('/auth/sessions/')
}

/** 踢出指定单个设备会话 */
export function revokeSession(sid: string) {
  return request.delete<ApiResponse<null>>(`/auth/sessions/${encodeURIComponent(sid)}/`)
}
