/**
 * 账户 API 模块（Schema-First，与 Backend/openapi.yaml 严格对齐）。
 */

import { request } from '@/api/instance'
import type { ApiResponse } from '@/types/response'
import type {
  AuthTokens,
  ChangePasswordParams,
  EmptyData,
  LoginParams,
  LogoutParams,
  PasswordResetConfirmParams,
  PasswordResetRequestParams,
  RegisterParams,
  SessionInfo,
  UserInfo,
} from '@/types/auth'

/** 用户登录 */
export function login(data: LoginParams) {
  return request.post<ApiResponse<AuthTokens>>('/auth/login/', data, {
    skipAuth: true,
  })
}

/** 用户注册（注册成功后后端直接签发双令牌并创建设备会话） */
export function register(data: RegisterParams) {
  return request.post<ApiResponse<AuthTokens>>('/auth/registration/', data, {
    skipAuth: true,
  })
}

/** 获取当前登录用户信息 */
export function getCurrentUser() {
  return request.get<ApiResponse<UserInfo>>('/auth/user/')
}

/** 用户登出（禁止随路由切换被自动取消，确保后端会话被可靠吊销） */
export function logout(options?: LogoutParams) {
  return request.post<ApiResponse<EmptyData>>(
    '/auth/logout/',
    { all_devices: Boolean(options?.all_devices) },
    {
      cancelOnRouteChange: false,
      skipTokenRefresh: true,
    }
  )
}

/** 修改当前用户密码（成功后后端签发新令牌对并吊销旧会话） */
export function changePassword(data: ChangePasswordParams) {
  return request.post<ApiResponse<AuthTokens>>('/auth/password/change/', data)
}

/** 申请密码重置（仅向账号已绑定的匹配邮箱异步发送一次性重置令牌） */
export function requestPasswordReset(data: PasswordResetRequestParams) {
  return request.post<ApiResponse<EmptyData>>('/auth/password/reset/request/', data, {
    skipAuth: true,
  })
}

/** 确认重置密码 */
export function confirmPasswordReset(data: PasswordResetConfirmParams) {
  return request.post<ApiResponse<EmptyData>>('/auth/password/reset/confirm/', data, {
    skipAuth: true,
  })
}

/** 查询当前账号所有在线设备会话 */
export function listSessions() {
  return request.get<ApiResponse<SessionInfo[]>>('/auth/sessions/')
}

/** 踢出指定单个设备会话 */
export function revokeSession(sid: string) {
  return request.delete<ApiResponse<EmptyData>>(`/auth/sessions/${encodeURIComponent(sid)}/`, {
    invalidateCache: '/auth/sessions/',
  })
}
