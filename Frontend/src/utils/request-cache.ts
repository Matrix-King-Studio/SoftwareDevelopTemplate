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
export const cloneCacheValue = <T>(value: T): T => {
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
 * 内存缓存管理器（LRU 容量上限 + 深拷贝防篡改 + 世代号防登出回写 + 并发请求合并 + 模式失效）
 */
class CacheManager {
  private cache = new Map<string, CacheItem<unknown>>()
  private pendingRequests = new Map<string, Promise<unknown>>()
  private readonly maxEntries: number
  /** 每次 clear() 递增，防止登出前发出的在途 GET 响应回来后把旧用户数据重新写回缓存 */
  private epoch = 0

  constructor(maxEntries = 200) {
    this.maxEntries = maxEntries
  }

  /** 获取当前缓存世代号 */
  getEpoch(): number {
    return this.epoch
  }

  /** 写入缓存，ttl 毫秒后过期；若提供 expectedEpoch 且与当前不符则放弃写入 */
  set<T>(key: string, data: T, ttl = 5000, expectedEpoch?: number): void {
    if (expectedEpoch !== undefined && expectedEpoch !== this.epoch) {
      return
    }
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

  /** 读取缓存副本并刷新 LRU 位置，未命中或过期返回 undefined（消除 has+get TOCTOU） */
  getOrUndefined<T>(key: string): T | undefined {
    const item = this.cache.get(key) as CacheItem<T> | undefined
    if (!item) return undefined
    if (Date.now() > item.expireTime) {
      this.cache.delete(key)
      return undefined
    }
    // 命中后移到 Map 尾部以维护 LRU 顺序
    this.cache.delete(key)
    this.cache.set(key, item)
    return cloneCacheValue(item.data)
  }

  /** 读取缓存副本，未命中或过期返回 null */
  get<T>(key: string): T | null {
    const result = this.getOrUndefined<T>(key)
    return result === undefined ? null : result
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

  /** 按 URL 路径前缀精确边界失效缓存（递增 epoch 防在途 GET 回写，避免 /orders 误杀 /orders-archive） */
  invalidateByPrefix(urlPrefix: string): void {
    this.epoch += 1
    const normalized = urlPrefix.replace(/\/+$/, '') || '/'
    const prefixWithSlash = normalized === '/' ? '/' : `${normalized}/`
    for (const key of Array.from(this.cache.keys())) {
      const idx = key.indexOf('GET_')
      if (idx === -1) continue
      const rest = key.slice(idx + 4)
      const pathPart = rest.split('_')[0] || ''
      const normalizedPath = pathPart.replace(/\/+$/, '') || '/'
      if (
        normalized === '/' ||
        normalizedPath === normalized ||
        pathPart.startsWith(prefixWithSlash)
      ) {
        this.cache.delete(key)
        this.pendingRequests.delete(key)
      }
    }
  }

  /** 按正则或子串失效匹配的缓存项（递增 epoch 防回写，且移除 RegExp 的 g/y 标志避免 lastIndex 漏删） */
  invalidateByPattern(pattern: string | RegExp): void {
    this.epoch += 1
    const statelessPattern =
      pattern instanceof RegExp
        ? new RegExp(pattern.source, pattern.flags.replace(/[gy]/g, ''))
        : pattern
    for (const key of Array.from(this.cache.keys())) {
      const matched =
        typeof statelessPattern === 'string'
          ? key.includes(statelessPattern)
          : statelessPattern.test(key)
      if (matched) {
        this.cache.delete(key)
        this.pendingRequests.delete(key)
      }
    }
  }

  /** 清空全部缓存并推进世代号（登出时调用） */
  clear(): void {
    this.epoch += 1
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

  /** 获取正在进行中的相同请求（返回独立深拷贝副本，防止并发调用方共享可变引用） */
  getPending<T>(key: string): Promise<T> | null {
    const pending = this.pendingRequests.get(key) as Promise<T> | undefined
    if (!pending) return null
    return pending.then(result => cloneCacheValue(result))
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
    return request.then(result => cloneCacheValue(result))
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
