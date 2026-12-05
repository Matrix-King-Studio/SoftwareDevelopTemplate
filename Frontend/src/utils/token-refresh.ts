import axios, { type AxiosInstance } from 'axios'
import { API_CONFIG, BUSINESS_CODE, ERROR_CODE, HEADER_KEYS } from '@/config/api'
import { ApiError, ErrorType } from '@/types/error'
import { getToken, setToken, setRefreshToken, getRefreshToken, clearAllTokens } from '@/utils/token'
import { generateTraceId } from '@/utils/request-helpers'
import type { ApiResponse } from '@/types/response'
import type { RefreshTokenResult } from '@/types/auth'
import router from '@/router'

interface RefreshQueueItem {
  resolve: (token: string) => void
  reject: (error: unknown) => void
  cleanup?: () => void
}

export interface AuthLifecycleHandlers {
  /** 令牌静默刷新成功后触发，供状态层同步内存 token */
  onTokenRefreshed?: (accessToken: string, refreshToken?: string) => void
  /** 令牌彻底失效触发登出跳转前触发，供状态层清空内存态与本地用户信息 */
  onAuthExpired?: () => void
}

const WEB_LOCK_NAME = 'apptemplate:token-refresh-lock'
const STORAGE_LOCK_KEY = 'apptemplate:token-refresh-lease'
const STORAGE_LOCK_TTL_MS = 10_000

/** 跨标签页互斥锁：优先使用浏览器原生 Web Locks API，不支持时降级为 localStorage 短租约锁 */
async function withCrossTabRefreshLock<T>(task: () => Promise<T>): Promise<T> {
  if (
    typeof navigator !== 'undefined' &&
    navigator.locks &&
    typeof navigator.locks.request === 'function'
  ) {
    return navigator.locks.request(WEB_LOCK_NAME, { mode: 'exclusive' }, task)
  }

  if (typeof localStorage === 'undefined') {
    return task()
  }

  const owner = `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
  const deadline = Date.now() + STORAGE_LOCK_TTL_MS

  while (Date.now() < deadline) {
    const raw = localStorage.getItem(STORAGE_LOCK_KEY)
    let lockedByOther = false
    if (raw) {
      try {
        const parsed = JSON.parse(raw) as { owner?: string; expiresAt?: number }
        if (parsed.owner && parsed.owner !== owner && (parsed.expiresAt ?? 0) > Date.now()) {
          lockedByOther = true
        }
      } catch {
        // 忽略损坏锁记录
      }
    }
    if (!lockedByOther) {
      localStorage.setItem(
        STORAGE_LOCK_KEY,
        JSON.stringify({ owner, expiresAt: Date.now() + STORAGE_LOCK_TTL_MS })
      )
      break
    }
    await new Promise(resolve => setTimeout(resolve, 60))
  }

  try {
    return await task()
  } finally {
    try {
      const current = localStorage.getItem(STORAGE_LOCK_KEY)
      if (current && current.includes(owner)) {
        localStorage.removeItem(STORAGE_LOCK_KEY)
      }
    } catch {
      // 忽略清理异常
    }
  }
}

/** 构造标准认证过期 ApiError，避免请求拦截器排队的请求把刷新失败误分类为 NETWORK_ERROR */
export const createAuthExpiredError = (originalError?: unknown, requestId?: string): ApiError => {
  const message = '登录已过期，请重新登录'
  return new ApiError(
    ErrorType.HTTP_ERROR,
    message,
    BUSINESS_CODE.UNAUTHORIZED,
    BUSINESS_CODE.UNAUTHORIZED,
    originalError,
    undefined,
    requestId,
    { code: ERROR_CODE.AUTH_REFRESH_INVALID, detail: message }
  )
}

/**
 * Token 刷新管理器
 *
 * 负责在 access_token 过期（401）时，用 refresh_token 换取新的令牌对：
 * - 单标签页内通过 refreshQueue 保证并发 401 只刷新一次
 * - 多标签页间通过 Web Locks / storage 租约锁互斥，拿到锁后先核验其他标签页是否已完成轮换，
 *   直接复用最新 access_token，防止并发提交同一一次性 refresh_token 触发后端重放检测全端互踢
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
  private async refreshToken(
    axiosInstance: AxiosInstance,
    failedAccessToken?: string
  ): Promise<string> {
    const snapshotRefresh = getRefreshToken()
    if (!snapshotRefresh) {
      throw createAuthExpiredError(new Error('未找到 refresh token'))
    }

    return withCrossTabRefreshLock(async () => {
      // 获取跨 Tab 锁后复查：若另一标签页已先完成刷新，直接复用新 token 而不重复消费旧 refresh_token
      const latestAccess = getToken()
      const latestRefresh = getRefreshToken()
      if (
        latestAccess &&
        ((failedAccessToken && latestAccess !== failedAccessToken) ||
          (latestRefresh && latestRefresh !== snapshotRefresh))
      ) {
        this.handlers.onTokenRefreshed?.(latestAccess, latestRefresh ?? undefined)
        return latestAccess
      }

      if (!latestRefresh) {
        throw createAuthExpiredError(new Error('未找到 refresh token'))
      }

      const baseURL = (axiosInstance.defaults.baseURL || API_CONFIG.baseURL || '').replace(
        /\/+$/,
        ''
      )

      // 使用独立的 axios 调用，避免走主实例拦截器造成递归刷新
      const response = await axios.post<ApiResponse<RefreshTokenResult>>(
        `${baseURL}/auth/token/refresh/`,
        { refresh_token: latestRefresh },
        {
          timeout: API_CONFIG.timeout as number,
          withCredentials: API_CONFIG.withCredentials,
          headers: {
            [HEADER_KEYS.TRACE_ID]: generateTraceId(),
          },
        }
      )

      const envelope = response.data
      const bizCode = typeof envelope?.code === 'number' ? envelope.code : response.status
      const payload = envelope?.data
      if (
        bizCode < 200 ||
        bizCode >= 300 ||
        !payload ||
        typeof payload.access_token !== 'string' ||
        !payload.access_token
      ) {
        throw createAuthExpiredError(new Error('刷新接口返回的令牌结构无效'))
      }

      setToken(payload.access_token)
      if (typeof payload.refresh_token === 'string' && payload.refresh_token) {
        setRefreshToken(payload.refresh_token)
      }
      this.handlers.onTokenRefreshed?.(payload.access_token, payload.refresh_token)
      return payload.access_token
    })
  }

  private enqueueWaiter(signal?: AbortSignal): Promise<string> {
    if (signal?.aborted) {
      return Promise.reject(new ApiError(ErrorType.CANCEL_ERROR, '请求已取消'))
    }
    return new Promise((resolve, reject) => {
      const item: RefreshQueueItem = { resolve, reject }
      if (signal) {
        const onAbort = () => {
          const idx = this.refreshQueue.indexOf(item)
          if (idx !== -1) {
            this.refreshQueue.splice(idx, 1)
          }
          reject(new ApiError(ErrorType.CANCEL_ERROR, '请求已取消'))
        }
        signal.addEventListener('abort', onAbort, { once: true })
        item.cleanup = () => signal.removeEventListener('abort', onAbort)
      }
      this.refreshQueue.push(item)
    })
  }

  /** 处理并发请求时的 Token 刷新，确保只刷新一次 */
  async handleRefresh(
    axiosInstance: AxiosInstance,
    options?: { failedAccessToken?: string; signal?: AbortSignal }
  ): Promise<string> {
    if (this.isRefreshing) {
      return this.enqueueWaiter(options?.signal)
    }

    this.isRefreshing = true

    try {
      const newToken = await this.refreshToken(axiosInstance, options?.failedAccessToken)
      const queue = this.refreshQueue
      this.refreshQueue = []
      queue.forEach(({ resolve, cleanup }) => {
        cleanup?.()
        resolve(newToken)
      })
      return newToken
    } catch (error) {
      const authError = error instanceof ApiError ? error : createAuthExpiredError(error)
      const queue = this.refreshQueue
      this.refreshQueue = []
      queue.forEach(({ reject, cleanup }) => {
        cleanup?.()
        reject(authError)
      })
      throw authError
    } finally {
      this.isRefreshing = false
    }
  }

  /** 如有 refresh 正在进行则等待其完成（感知调用方 AbortSignal，避免组件卸载仍挂起） */
  async waitForRefreshIfNeeded(signal?: AbortSignal): Promise<string | null> {
    if (!this.isRefreshing) return null
    return this.enqueueWaiter(signal)
  }

  /** 清除本地与内存态登录信息并跳转登录页（带防重入、回跳地址与安全枚举 reason） */
  redirectToLogin(reason: 'expired' | 'revoked' = 'expired'): void {
    clearAllTokens()
    this.handlers.onAuthExpired?.()

    const currentRoute = router.currentRoute.value
    if (this.isRedirecting || currentRoute.path === '/signup_login') {
      return
    }

    this.isRedirecting = true
    const redirect =
      currentRoute.fullPath && currentRoute.fullPath !== '/' ? currentRoute.fullPath : undefined
    const query: Record<string, string> = { reason }
    if (redirect) {
      query.redirect = redirect
    }

    void router.replace({ path: '/signup_login', query }).finally(() => {
      this.isRedirecting = false
    })
  }
}

export const tokenRefreshManager = new TokenRefreshManager()
