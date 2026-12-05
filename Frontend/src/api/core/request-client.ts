import axios, { type AxiosInstance, type AxiosRequestConfig } from 'axios'
import { generateRequestKey } from '@/utils/request-helpers'
import { cacheManager } from '@/utils/request-cache'
import { getToken } from '@/utils/token'
import { ApiError, ErrorType } from '@/types/error'
import { setupInterceptors } from './request-interceptors'
import type { RequestConfig } from './request-config'

type CacheScope = NonNullable<RequestConfig['cache']>['scope']

interface TokenCachePayload {
  /** JWT 用户主体 ID（对应后端 TokenService 签发的 user_id） */
  user_id?: unknown
  /** 兼容历史/多端载荷字段 */
  subject_id?: unknown
  /** JWT 所属终端（可选，多端场景扩展） */
  terminal?: unknown
  /** JWT 令牌版本号（登出/改密递增，刷新 access_token 时保持不变） */
  token_version?: unknown
  /** JWT 过期时间戳（秒） */
  exp?: unknown
}

/** 解码 JWT payload 的 base64url 字段（按 UTF-8 解码，支持中文用户名等非 ASCII 字符） */
export const decodeBase64Url = (value: string): string => {
  const base64 = value.replace(/-/g, '+').replace(/_/g, '/')
  const normalizedBase64 = base64.padEnd(Math.ceil(base64.length / 4) * 4, '=')
  const binary = atob(normalizedBase64)
  const bytes = Uint8Array.from(binary, char => char.charCodeAt(0))
  return new TextDecoder('utf-8').decode(bytes)
}

/** 解析 JWT payload，失败时返回 null */
export const parseTokenPayload = (token: string): TokenCachePayload | null => {
  const [, payload] = token.split('.')

  if (!payload) return null

  try {
    const parsed = JSON.parse(decodeBase64Url(payload)) as unknown

    if (!parsed || typeof parsed !== 'object') return null

    return parsed as TokenCachePayload
  } catch {
    return null
  }
}

/** 为无法解析的 token 生成短哈希，避免把完整 token 放入缓存 key */
const hashToken = (token: string): string => {
  let hash = 0

  for (let index = 0; index < token.length; index += 1) {
    hash = (hash * 31 + token.charCodeAt(index)) >>> 0
  }

  return hash.toString(36)
}

/** 根据给定 token 生成 auth 缓存命名空间，与后端 JWT 字段（user_id + token_version）对齐 */
export const buildAuthCacheNamespace = (token: string | null): string => {
  if (!token) return 'auth:anonymous'

  const payload = parseTokenPayload(token)
  const subjectId = payload?.user_id ?? payload?.subject_id

  if (subjectId !== undefined && payload?.token_version !== undefined) {
    const terminal = payload.terminal !== undefined ? String(payload.terminal) : 'default'
    return `auth:${terminal}:${String(subjectId)}:${String(payload.token_version)}`
  }

  return `auth:${hashToken(token)}`
}

/** 根据请求配置生成带 public/auth 隔离的 GET 缓存 key */
const generateScopedCacheKey = (url: string, config: RequestConfig): string => {
  const scope: CacheScope = config.cache?.scope || (config.skipAuth ? 'public' : 'auth')
  const namespace = scope === 'public' ? 'public' : buildAuthCacheNamespace(getToken())

  return `${namespace}:${generateRequestKey(url, 'GET', config.params)}`
}

/** 写操作完成后按声明失效关联的 GET 读缓存 */
const applyCacheInvalidation = (config?: RequestConfig): void => {
  const rules = config?.invalidateCache
  if (!rules) return
  const list = Array.isArray(rules) ? rules : [rules]
  for (const rule of list) {
    if (typeof rule === 'string') {
      cacheManager.invalidateByPrefix(rule)
    } else {
      cacheManager.invalidateByPattern(rule)
    }
  }
}

/** 为等待共享 pending 请求的独立调用方附加本地 AbortSignal 感知（不连坐取消共享底层请求） */
const raceWithLocalAbort = <T>(promise: Promise<T>, signal?: AbortSignal): Promise<T> => {
  if (!signal) return promise
  if (signal.aborted) {
    return Promise.reject(new ApiError(ErrorType.CANCEL_ERROR, '请求已取消'))
  }
  return new Promise<T>((resolve, reject) => {
    const onAbort = () => reject(new ApiError(ErrorType.CANCEL_ERROR, '请求已取消'))
    signal.addEventListener('abort', onAbort, { once: true })
    promise.then(
      val => {
        signal.removeEventListener('abort', onAbort)
        resolve(val)
      },
      err => {
        signal.removeEventListener('abort', onAbort)
        reject(err)
      }
    )
  })
}

/**
 * 请求客户端
 *
 * 对 axios 实例做语义化封装，统一返回 `response.data`（已被响应拦截器处理为业务体）。
 * 泛型 T 即业务返回类型，通常为 `ApiResponse<XXX>`。
 *
 * GET 请求支持缓存：在 config.cache.enable=true 时启用，并对并发的相同请求做独立克隆合并；
 * 写操作支持通过 config.invalidateCache 自动失效关联的读缓存。
 */
export class Request {
  private instance: AxiosInstance
  private enableTokenRefresh: boolean

  /** 暴露底层 axios 实例，供外部模块按需挂载拦截器 */
  get axiosInstance(): AxiosInstance {
    return this.instance
  }

  constructor(config: AxiosRequestConfig, enableTokenRefresh = true) {
    this.instance = axios.create(config)
    this.enableTokenRefresh = enableTokenRefresh
    setupInterceptors(this.instance, this.enableTokenRefresh)
  }

  async get<T = unknown>(url: string, config?: RequestConfig): Promise<T> {
    if (config?.cache?.enable) {
      const cacheKey = generateScopedCacheKey(url, config)
      const cached = cacheManager.getOrUndefined<T>(cacheKey)
      if (cached !== undefined) {
        return cached
      }

      const callerSignal = config.signal instanceof AbortSignal ? config.signal : undefined
      const pendingRequest = cacheManager.getPending<T>(cacheKey)
      if (pendingRequest) {
        return raceWithLocalAbort(pendingRequest, callerSignal)
      }

      const epoch = cacheManager.getEpoch()
      // 共享底层请求不直接绑定单个订阅者的 signal，避免组件 A 卸载连坐取消组件 B 的合并请求
      const sharedConfig: RequestConfig = callerSignal ? { ...config, signal: undefined } : config
      const request = this.instance.get(url, sharedConfig).then(result => {
        cacheManager.set(cacheKey, result as T, config.cache?.ttl, epoch)
        return result as T
      })

      return raceWithLocalAbort(cacheManager.setPending(cacheKey, request), callerSignal)
    }
    return this.instance.get(url, config) as Promise<T>
  }

  async post<T = unknown>(url: string, data?: unknown, config?: RequestConfig): Promise<T> {
    const result = (await this.instance.post(url, data, config)) as T
    applyCacheInvalidation(config)
    return result
  }

  async put<T = unknown>(url: string, data?: unknown, config?: RequestConfig): Promise<T> {
    const result = (await this.instance.put(url, data, config)) as T
    applyCacheInvalidation(config)
    return result
  }

  async patch<T = unknown>(url: string, data?: unknown, config?: RequestConfig): Promise<T> {
    const result = (await this.instance.patch(url, data, config)) as T
    applyCacheInvalidation(config)
    return result
  }

  async delete<T = unknown>(url: string, config?: RequestConfig): Promise<T> {
    const result = (await this.instance.delete(url, config)) as T
    applyCacheInvalidation(config)
    return result
  }

  request<T = unknown>(config: RequestConfig): Promise<T> {
    return this.instance.request(config) as Promise<T>
  }
}
