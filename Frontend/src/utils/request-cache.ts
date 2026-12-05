interface CacheItem<T> {
  data: T
  expireTime: number
}

/** GET 请求缓存配置 */
export interface CacheConfig {
  /** 是否启用缓存 */
  enable?: boolean
  /** 缓存隔离范围：public 跨登录态复用，auth 按当前 token 主体隔离 */
  scope?: 'public' | 'auth'
  /** 缓存时间（毫秒），默认 5000ms */
  ttl?: number
}

/** 深拷贝缓存值，防止调用方原地修改返回对象污染缓存 */
const cloneCacheValue = <T>(value: T): T => {
  if (value === null || typeof value !== 'object') return value
  if (typeof structuredClone === 'function') {
    try {
      return structuredClone(value)
    } catch {
      // 含不可克隆对象时回退到 JSON 拷贝或原引用
    }
  }
  try {
    return JSON.parse(JSON.stringify(value)) as T
  } catch {
    return value
  }
}

/**
 * 内存缓存管理器（LRU 容量上限 + 深拷贝防篡改 + 并发请求合并）
 */
class CacheManager {
  private cache = new Map<string, CacheItem<unknown>>()
  private pendingRequests = new Map<string, Promise<unknown>>()
  private readonly maxEntries: number

  constructor(maxEntries = 200) {
    this.maxEntries = maxEntries
  }

  /** 写入缓存，ttl 毫秒后过期；超出容量上限时先清理过期项再按 LRU 淘汰最久未用条目 */
  set<T>(key: string, data: T, ttl = 5000): void {
    if (this.cache.has(key)) {
      this.cache.delete(key)
    } else if (this.cache.size >= this.maxEntries) {
      this.clearExpired()
      while (this.cache.size >= this.maxEntries) {
        const oldestKey = this.cache.keys().next().value
        if (oldestKey === undefined) break
        this.cache.delete(oldestKey)
      }
    }
    this.cache.set(key, { data: cloneCacheValue(data), expireTime: Date.now() + ttl })
  }

  /** 读取缓存副本并刷新 LRU 位置，过期返回 null 并清除 */
  get<T>(key: string): T | null {
    const item = this.cache.get(key) as CacheItem<T> | undefined
    if (!item) return null
    if (Date.now() > item.expireTime) {
      this.cache.delete(key)
      return null
    }
    // 命中后移到 Map 尾部以维护 LRU 顺序
    this.cache.delete(key)
    this.cache.set(key, item)
    return cloneCacheValue(item.data)
  }

  /** 判断缓存是否存在且未过期 */
  has(key: string): boolean {
    const item = this.cache.get(key)
    if (!item) return false
    if (Date.now() > item.expireTime) {
      this.cache.delete(key)
      return false
    }
    return true
  }

  /** 删除指定缓存 */
  delete(key: string): void {
    this.cache.delete(key)
    this.pendingRequests.delete(key)
  }

  /** 清空全部缓存（登出时调用） */
  clear(): void {
    this.cache.clear()
    this.pendingRequests.clear()
  }

  /** 清理已过期缓存 */
  clearExpired(): void {
    const now = Date.now()
    this.cache.forEach((item, key) => {
      if (now > item.expireTime) {
        this.cache.delete(key)
      }
    })
  }

  /** 当前缓存条目数 */
  size(): number {
    return this.cache.size
  }

  /** 获取正在进行中的相同请求（用于请求合并） */
  getPending<T>(key: string): Promise<T> | null {
    return (this.pendingRequests.get(key) as Promise<T> | undefined) || null
  }

  /** 登记一个进行中的请求，完成后自动清除登记 */
  setPending<T>(key: string, request: Promise<T>): Promise<T> {
    this.pendingRequests.set(key, request)
    request
      .finally(() => {
        if (this.pendingRequests.get(key) === request) {
          this.pendingRequests.delete(key)
        }
      })
      .catch(() => undefined)
    return request
  }
}

export const cacheManager = new CacheManager()

let cleanupTimer: ReturnType<typeof setInterval> | null = null

/** 启动缓存清理定时器（仅初始化一次，建议在 bootstrap.ts 调用） */
export const ensureCacheCleanupStarted = (): void => {
  if (cleanupTimer !== null) return
  cleanupTimer = setInterval(() => {
    cacheManager.clearExpired()
  }, 60000)
}

/** 停止缓存清理定时器 */
export const stopCacheCleanup = (): void => {
  if (cleanupTimer !== null) {
    clearInterval(cleanupTimer)
    cleanupTimer = null
  }
}
