/**
 * 账户领域类型契约（Schema-First：直接由 OpenAPI 生成类型派生）
 *
 * 后端字段改动后运行 `npm run api:types` 即可在 `vue-tsc` 编译期捕获所有前后端契约漂移。
 */
import type { components } from './openapi.generated'

type Schemas = components['schemas']

/** 当前登录用户信息 */
export type UserInfo = Schemas['UserInfo']

/** 登录接口请求参数 */
export type LoginParams = Schemas['LoginRequest']

/** 注册接口请求参数 */
export type RegisterParams = Schemas['RegisterRequest']

/** 登出接口请求参数 */
export type LogoutParams = Partial<Schemas['LogoutRequest']>

/** 修改密码请求参数 */
export type ChangePasswordParams = Schemas['ChangePasswordRequest']

/** 申请密码重置参数 */
export type PasswordResetRequestParams = Schemas['PasswordResetRequestRequest']

/** 确认密码重置参数 */
export type PasswordResetConfirmParams = Schemas['PasswordResetConfirmRequest']

/** 在线设备会话信息 */
export type SessionInfo = Schemas['SessionItem']

/** 登录/注册/改密成功后的令牌载荷 */
export type AuthTokens = Schemas['AuthTokens']

/** 刷新令牌接口的 data 载荷 */
export type RefreshTokenResult = Schemas['RefreshTokenResult']

/** 空响应体 data 占位类型 */
export type EmptyData = Schemas['EmptyEnvelope']['data']
