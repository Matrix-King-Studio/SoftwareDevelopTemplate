import { ref, computed } from 'vue'
import { defineStore } from 'pinia'
import * as accountApi from '@/api/modules/account'
import { getToken, getRefreshToken, setToken, setRefreshToken, clearAllTokens } from '@/auth/token'
import { tokenRefreshManager } from '@/auth/token-refresh'
import { createAuthTabSync } from '@/auth/auth-sync'
import { cacheManager } from '@/api/core/request-cache'
import { cancelManager } from '@/api/core/request-cancel'
import { getFeedbackMessage } from '@/utils/message'
import { parseTokenPayload } from '@/api/core/request-client'
import { ApiError, ErrorType } from '@/types/error'
import router from '@/router'
import { sanitizeRedirect } from '@/router/guards'
import type {
  ChangePasswordParams,
  LogoutParams,
  PasswordResetConfirmParams,
  PasswordResetRequestParams,
  SessionInfo,
  UserInfo,
} from '@/types/auth'

/** 本地存储中保存用户信息的键名（token 由 auth/token.ts 统一管理） */
const STORAGE_KEY_USER = 'auth_user'

/** 校验持久化用户对象结构，防止被篡改的 localStorage 数据骗过登录态检查 */
const isValidUserInfo = (value: unknown): value is UserInfo => {
  if (!value || typeof value !== 'object') return false
  const candidate = value as Record<string, unknown>
  return (
    typeof candidate.id === 'number' &&
    typeof candidate.username === 'string' &&
    candidate.username.length > 0
  )
}

/** 判断 JWT 是否已经明确过期 */
const isJwtExpired = (jwtToken: string): boolean => {
  const payload = parseTokenPayload(jwtToken)
  if (!payload || typeof payload.exp !== 'number') return false
  return payload.exp * 1000 <= Date.now()
}

/** 提取字段级校验错误映射，供表单组件逐字段高亮回显 */
const extractFieldErrors = (err: unknown): Record<string, string[]> | undefined => {
  return err instanceof ApiError ? err.fieldErrors : undefined
}

/** 判断异常是否为路由切换或防重复点击触发的主动取消（不应作为红色错误弹窗打扰用户） */
const isCancelError = (err: unknown): boolean => {
  return err instanceof ApiError && err.type === ErrorType.CANCEL_ERROR
}

/**
 * 账户状态管理
 *
 * 完整覆盖登录、注册、单/全端登出、改密、密码重置、多设备会话管理与跨标签页实时同步。
 */
export const useAccountStore = defineStore('account', () => {
  /** 当前登录用户信息 */
  const userInfo = ref<UserInfo | null>(null)
  /** 访问令牌（来源于 localStorage，便于组件内引用） */
  const token = ref<string | null>(null)
  /** 请求进行中标志 */
  const isLoading = ref<boolean>(false)
  /** 最近一次错误信息 */
  const error = ref<string | null>(null)

  let tabSync: ReturnType<typeof createAuthTabSync> | null = null

  /** 是否已登录 */
  const isLoggedIn = computed(() => !!userInfo.value && !!token.value)

  /** 从 localStorage 恢复内存态（校验结构并检查令牌有效性） */
  const restoreFromStorage = () => {
    try {
      const savedToken = getToken()
      const savedRefresh = getRefreshToken()
      const savedUserRaw = localStorage.getItem(STORAGE_KEY_USER)
      const parsedUser = savedUserRaw ? (JSON.parse(savedUserRaw) as unknown) : null

      // access_token 已过期且没有任何 refresh_token 可续签时直接清理失效态
      if (savedToken && isJwtExpired(savedToken) && !savedRefresh) {
        clearAuthState(false)
        return
      }

      if (savedToken && isValidUserInfo(parsedUser)) {
        token.value = savedToken
        userInfo.value = {
          id: parsedUser.id,
          username: parsedUser.username,
          email: typeof parsedUser.email === 'string' ? parsedUser.email : '',
          roles: Array.isArray(parsedUser.roles) ? parsedUser.roles : [],
        }
      } else {
        token.value = null
        userInfo.value = null
        if (!savedToken && savedUserRaw) {
          localStorage.removeItem(STORAGE_KEY_USER)
        }
      }
    } catch (err) {
      console.error('恢复登录状态失败:', err)
      clearAuthState(false)
    }
  }

  /** 保存登录状态：先落盘用户信息再写 token，避免 storage 事件触发时另一标签页读到空用户信息 */
  const saveAuthState = (accessToken: string, refreshToken: string, newUserInfo: UserInfo) => {
    localStorage.setItem(STORAGE_KEY_USER, JSON.stringify(newUserInfo))
    setRefreshToken(refreshToken)
    setToken(accessToken)
    token.value = accessToken
    userInfo.value = newUserInfo
    tabSync?.broadcast('login')
  }

  /** 清除登录状态、清空缓存并中止全部在途业务请求 */
  const clearAuthState = (shouldBroadcast = true) => {
    cancelManager.cancelAllRequests('登录状态已退出')
    cacheManager.clear()
    clearAllTokens()
    token.value = null
    userInfo.value = null
    localStorage.removeItem(STORAGE_KEY_USER)
    if (shouldBroadcast) {
      tabSync?.broadcast('logout')
    }
  }

  /** 释放跨标签页同步监听（供测试与卸载场景调用，防监听泄漏） */
  const disposeAuthSync = () => {
    tabSync?.dispose()
    tabSync = null
  }

  /** 初始化：恢复登录态，绑定令牌生命周期回调与跨标签页同步 */
  const initializeAuth = () => {
    tokenRefreshManager.setLifecycleHandlers({
      onTokenRefreshed: accessToken => {
        token.value = accessToken
        tabSync?.broadcast('token-refreshed')
      },
      onAuthExpired: () => {
        cancelManager.cancelAllRequests('登录已过期')
        cacheManager.clear()
        token.value = null
        userInfo.value = null
        localStorage.removeItem(STORAGE_KEY_USER)
        tabSync?.broadcast('logout')
      },
    })

    if (!tabSync) {
      tabSync = createAuthTabSync(event => {
        if (event.type === 'logout') {
          cancelManager.cancelAllRequests('其他标签页已退出登录')
          cacheManager.clear()
          token.value = null
          userInfo.value = null
          const currentRoute = router.currentRoute.value
          const requiresProtectedAccess =
            Boolean(currentRoute?.meta?.requiresAuth) ||
            Boolean(currentRoute?.meta?.roles && currentRoute.meta.roles.length > 0)
          if (requiresProtectedAccess) {
            void router.replace({
              path: '/signup_login',
              query: { reason: 'revoked', redirect: currentRoute.fullPath },
            })
          }
        } else {
          restoreFromStorage()
          const currentRoute = router.currentRoute.value
          if (event.type === 'login' && isLoggedIn.value && currentRoute?.meta?.guestOnly) {
            void router.replace(sanitizeRedirect(currentRoute.query?.redirect))
          }
        }
      })
    }

    restoreFromStorage()
  }

  /** 登录 */
  const login = async (username: string, password: string) => {
    isLoading.value = true
    error.value = null

    try {
      const res = await accountApi.login({ username, password })
      const { access_token, refresh_token, user } = res.data
      saveAuthState(access_token, refresh_token, user)
      return { success: true, data: res.data }
    } catch (err: unknown) {
      const msg = getFeedbackMessage(err, '登录失败')
      error.value = msg
      return { success: false, error: msg, fieldErrors: extractFieldErrors(err) }
    } finally {
      isLoading.value = false
    }
  }

  /** 注册并直接使用后端签发的令牌对完成登录（消除 7 天孤儿设备会话） */
  const register = async (username: string, password1: string, password2: string, email = '') => {
    isLoading.value = true
    error.value = null

    try {
      const payload = email.trim()
        ? { username, email: email.trim(), password1, password2 }
        : { username, password1, password2 }
      const res = await accountApi.register(payload)
      if (res.data?.access_token && res.data?.refresh_token && res.data?.user) {
        saveAuthState(res.data.access_token, res.data.refresh_token, res.data.user)
      }
      return { success: true, data: res.data }
    } catch (err: unknown) {
      const msg = getFeedbackMessage(err, '注册失败')
      error.value = msg
      return { success: false, error: msg, fieldErrors: extractFieldErrors(err) }
    } finally {
      isLoading.value = false
    }
  }

  /** 登出：支持单设备退出或全端退出（all_devices=true），完成后再清理本地状态 */
  const logout = async (options?: LogoutParams) => {
    try {
      if (token.value) {
        await accountApi.logout(options)
      }
    } catch {
      // 后端登出失败不阻断前端登出
    } finally {
      clearAuthState(true)
    }
  }

  /** 修改当前用户密码，并同步保存后端签发的新令牌对 */
  const changePassword = async (params: ChangePasswordParams) => {
    isLoading.value = true
    error.value = null
    try {
      const res = await accountApi.changePassword(params)
      const { access_token, refresh_token, user } = res.data
      localStorage.setItem(STORAGE_KEY_USER, JSON.stringify(user))
      setRefreshToken(refresh_token)
      setToken(access_token)
      token.value = access_token
      userInfo.value = user
      tabSync?.broadcast('token-refreshed')
      return { success: true, data: res.data }
    } catch (err: unknown) {
      const msg = getFeedbackMessage(err, '修改密码失败')
      error.value = msg
      return { success: false, error: msg, fieldErrors: extractFieldErrors(err) }
    } finally {
      isLoading.value = false
    }
  }

  /** 申请密码重置 */
  const requestPasswordReset = async (params: PasswordResetRequestParams) => {
    isLoading.value = true
    error.value = null
    try {
      const res = await accountApi.requestPasswordReset(params)
      return { success: true, message: res.message }
    } catch (err: unknown) {
      const msg = getFeedbackMessage(err, '申请密码重置失败')
      error.value = msg
      return { success: false, error: msg, fieldErrors: extractFieldErrors(err) }
    } finally {
      isLoading.value = false
    }
  }

  /** 确认重置密码 */
  const confirmPasswordReset = async (params: PasswordResetConfirmParams) => {
    isLoading.value = true
    error.value = null
    try {
      const res = await accountApi.confirmPasswordReset(params)
      return { success: true, message: res.message }
    } catch (err: unknown) {
      const msg = getFeedbackMessage(err, '重置密码失败')
      error.value = msg
      return { success: false, error: msg, fieldErrors: extractFieldErrors(err) }
    } finally {
      isLoading.value = false
    }
  }

  /** 拉取在线设备会话列表 */
  const listSessions = async (): Promise<{
    success: boolean
    cancelled?: boolean
    data?: SessionInfo[]
    error?: string
  }> => {
    try {
      const res = await accountApi.listSessions()
      return { success: true, data: res.data }
    } catch (err: unknown) {
      if (isCancelError(err)) {
        return { success: false, cancelled: true }
      }
      return { success: false, error: getFeedbackMessage(err, '获取设备列表失败') }
    }
  }

  /** 踢出指定设备会话 */
  const revokeSession = async (sid: string) => {
    try {
      await accountApi.revokeSession(sid)
      return { success: true }
    } catch (err: unknown) {
      if (isCancelError(err)) {
        return { success: false, cancelled: true }
      }
      return { success: false, error: getFeedbackMessage(err, '下线设备失败') }
    }
  }

  /** 拉取当前用户信息并刷新本地缓存 */
  const fetchUserInfo = async () => {
    try {
      const res = await accountApi.getCurrentUser()
      userInfo.value = res.data
      localStorage.setItem(STORAGE_KEY_USER, JSON.stringify(res.data))
      return { success: true, data: res.data }
    } catch (err: unknown) {
      if (isCancelError(err)) {
        return { success: false, cancelled: true }
      }
      const msg = getFeedbackMessage(err, '获取用户信息失败')
      error.value = msg
      return { success: false, error: msg }
    }
  }

  return {
    userInfo,
    token,
    isLoading,
    error,
    isLoggedIn,
    login,
    register,
    logout,
    changePassword,
    requestPasswordReset,
    confirmPasswordReset,
    listSessions,
    revokeSession,
    fetchUserInfo,
    initializeAuth,
    disposeAuthSync,
  }
})
