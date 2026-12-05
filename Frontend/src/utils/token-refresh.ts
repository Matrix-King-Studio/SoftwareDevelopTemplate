import axios, { type AxiosInstance } from 'axios'
import { API_CONFIG, HEADER_KEYS } from '@/config/api'
import { setToken, setRefreshToken, getRefreshToken, clearAllTokens } from '@/utils/token'
import { generateTraceId } from '@/utils/request-helpers'
import type { ApiResponse } from '@/types/response'
import type { RefreshTokenResult } from '@/types/auth'
import router from '@/router'

interface RefreshQueueItem {
  resolve: (token: string) => void
  reject: (error: unknown) => void
}

export interface AuthLifecycleHandlers {
  /** 令牌静默刷新成功后触发，供状态层同步内存 token */
  onTokenRefreshed?: (accessToken: string, refreshToken?: string) => void
  /** 令牌彻底失效触发登出跳转前触发，供状态层清空内存态与本地用户信息 */
  onAuthExpired?: () => void
}

/**
 * Token 刷新管理器
 *
 * 负责在 access_token 过期（401）时，用 refresh_token 换取新的令牌对，
 * 并保证“并发多个 401 请求只触发一次刷新”，其余请求排队等待刷新结果。
 *
 * 后端契约：刷新端点 `POST {baseURL}/auth/token/refresh/`，
 * 请求体 `{ refresh_token }`，成功返回 `{ code, message, data: { access_token, refresh_token? } }`。
 */
class TokenRefreshManager {
  private isRefreshing = false
  private isRedirecting = false
  private refreshQueue: RefreshQueueItem[] = []
  private handlers: AuthLifecycleHandlers = {}

  /** 注册认证生命周期回调，使 Pinia store 与令牌存储层保持单向同步 */
  setLifecycleHandlers(handlers: AuthLifecycleHandlers): void {
    this.handlers = handlers
  }

  /** 使用 refresh_token 换取新的 access_token（并同步保存轮换后的 refresh_token） */
  private async refreshToken(_axiosInstance: AxiosInstance): Promise<string> {
    const refreshToken = getRefreshToken()
    if (!refreshToken) {
      throw new Error('未找到 refresh token')
    }

    // 使用独立的 axios 调用，避免走主实例拦截器造成递归刷新
    const response = await axios.post<ApiResponse<RefreshTokenResult>>(
      `${API_CONFIG.baseURL}/auth/token/refresh/`,
      { refresh_token: refreshToken },
      {
        timeout: API_CONFIG.timeout as number,
        withCredentials: API_CONFIG.withCredentials,
        headers: {
          [HEADER_KEYS.TRACE_ID]: generateTraceId(),
        },
      }
    )

    const payload = response.data?.data
    if (!payload || typeof payload.access_token !== 'string' || !payload.access_token) {
      throw new Error('刷新接口返回的令牌结构无效')
    }

    setToken(payload.access_token)
    if (typeof payload.refresh_token === 'string' && payload.refresh_token) {
      setRefreshToken(payload.refresh_token)
    }
    this.handlers.onTokenRefreshed?.(payload.access_token, payload.refresh_token)
    return payload.access_token
  }

  /** 处理并发请求时的 Token 刷新，确保只刷新一次 */
  async handleRefresh(axiosInstance: AxiosInstance): Promise<string> {
    if (this.isRefreshing) {
      return new Promise((resolve, reject) => {
        this.refreshQueue.push({ resolve, reject })
      })
    }

    this.isRefreshing = true

    try {
      const newToken = await this.refreshToken(axiosInstance)
      this.refreshQueue.forEach(({ resolve }) => resolve(newToken))
      this.refreshQueue = []
      return newToken
    } catch (error) {
      this.refreshQueue.forEach(({ reject }) => reject(error))
      this.refreshQueue = []
      throw error
    } finally {
      this.isRefreshing = false
    }
  }

  /** 如有 refresh 正在进行则等待其完成 */
  async waitForRefreshIfNeeded(): Promise<string | null> {
    if (!this.isRefreshing) return null
    return new Promise((resolve, reject) => {
      this.refreshQueue.push({ resolve, reject })
    })
  }

  /** 清除本地与内存态登录信息并跳转登录页（带防重入与回跳地址） */
  redirectToLogin(message = '登录已过期，请重新登录'): void {
    clearAllTokens()
    this.handlers.onAuthExpired?.()

    const currentRoute = router.currentRoute.value
    if (this.isRedirecting || currentRoute.path === '/signup_login') {
      return
    }

    this.isRedirecting = true
    const redirect =
      currentRoute.fullPath && currentRoute.fullPath !== '/' ? currentRoute.fullPath : undefined
    const query: Record<string, string> = { message }
    if (redirect) {
      query.redirect = redirect
    }

    void router.replace({ path: '/signup_login', query }).finally(() => {
      this.isRedirecting = false
    })
  }
}

export const tokenRefreshManager = new TokenRefreshManager()
