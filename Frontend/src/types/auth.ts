/**
 * 当前登录用户信息
 *
 * 字段与后端 `account/serializers/auth.py` 的 UserInfoSerializer 对齐,
 * 改动需前后端同步。
 */
export interface UserInfo {
  /** 用户 ID */
  id: number
  /** 用户名 */
  username: string
}

/**
 * 登录接口请求参数
 */
export interface LoginParams {
  username: string
  password: string
}

/**
 * 注册接口请求参数
 */
export interface RegisterParams {
  username: string
  password1: string
  password2: string
}

/**
 * 修改密码请求参数
 */
export interface ChangePasswordParams {
  old_password: string
  new_password1: string
  new_password2: string
}

/** 申请密码重置参数 */
export interface PasswordResetRequestParams {
  username: string
  email?: string
}

/** 确认密码重置参数 */
export interface PasswordResetConfirmParams {
  username: string
  reset_token: string
  new_password1: string
  new_password2: string
}

/** 在线设备会话信息 */
export interface SessionInfo {
  sid: string
  device: string
  ip: string
  created_at: string
  last_active_at: string
  is_current: boolean
}

/**
 * 登录/注册成功后的令牌载荷
 *
 * ⚠️ 后端契约：登录/注册接口的 data 返回 access_token + refresh_token + expires_in + user。
 */
export interface AuthTokens {
  /** 访问令牌 */
  access_token: string
  /** 刷新令牌 */
  refresh_token: string
  /** 访问令牌过期秒数 */
  expires_in: number
  /** 当前用户信息 */
  user: UserInfo
}

/**
 * 刷新令牌接口的 data 载荷
 */
export interface RefreshTokenResult {
  /** 新的访问令牌 */
  access_token: string
  /** 轮换后的新刷新令牌 */
  refresh_token?: string
  /** 访问令牌过期秒数 */
  expires_in?: number
}
