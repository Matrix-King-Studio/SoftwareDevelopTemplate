import type { Router } from 'vue-router'

// eslint-disable-next-line no-control-regex
const UNSAFE_TARGET_CHARS = /[\u0000-\u001f\u007f\\]/

/** 校验 chunk 恢复目标路径为合法同源站内路径（允许 /signup_login 等任意站内路由） */
const sanitizeRecoveryTarget = (raw?: string): string => {
  if (!raw) return ''
  const trimmed = raw.trim()
  if (!trimmed.startsWith('/') || trimmed.startsWith('//') || UNSAFE_TARGET_CHARS.test(trimmed)) {
    return ''
  }
  try {
    const origin =
      typeof window !== 'undefined' && window.location?.origin
        ? window.location.origin
        : 'http://localhost'
    const parsed = new URL(trimmed, origin)
    if (parsed.origin !== origin) return ''
    return `${parsed.pathname}${parsed.search}${parsed.hash}`
  } catch {
    return ''
  }
}

const RELOAD_GUARD_KEY = 'apptemplate:chunk-reload-state'
const RELOAD_WINDOW_MS = 30_000
const MAX_RELOAD_ATTEMPTS = 2

const CHUNK_ERROR_PATTERNS = [
  /Failed to fetch dynamically imported module/i,
  /Importing a module script failed/i,
  /error loading dynamically imported module/i,
  /Loading chunk [\w-]+ failed/i,
  /Unable to preload CSS/i,
]

/** 判断异常是否属于发版后旧页面加载已失效静态 chunk 导致的失败 */
export function isChunkLoadError(error: unknown): boolean {
  const message =
    error instanceof Error
      ? error.message
      : typeof error === 'string'
        ? error
        : typeof (error as { message?: unknown } | null)?.message === 'string'
          ? String((error as { message: string }).message)
          : ''
  if (!message) return false
  return CHUNK_ERROR_PATTERNS.some(pattern => pattern.test(message))
}

interface RecoveryStorage {
  getItem(key: string): string | null
  setItem(key: string, value: string): void
  removeItem?(key: string): void
}

interface ReloadState {
  lastAttempt: number
  count: number
}

const parseState = (raw: string | null): ReloadState => {
  if (!raw) return { lastAttempt: 0, count: 0 }
  try {
    const parsed = JSON.parse(raw) as Partial<ReloadState>
    return {
      lastAttempt: typeof parsed.lastAttempt === 'number' ? parsed.lastAttempt : 0,
      count: typeof parsed.count === 'number' ? parsed.count : 0,
    }
  } catch {
    const legacy = Number(raw)
    return { lastAttempt: Number.isFinite(legacy) ? legacy : 0, count: legacy > 0 ? 1 : 0 }
  }
}

/**
 * 尝试自动刷新页面以拉取最新发版入口：
 * - 30 秒防重窗口 + 最多重试 2 次上限，杜绝永久性静态资源缺失导致的周期无限刷新
 */
export function tryRecoverFromChunkError(options?: {
  storage?: RecoveryStorage
  reload?: (targetPath?: string) => void
  targetPath?: string
  now?: () => number
}): boolean {
  const storage =
    options?.storage ?? (typeof sessionStorage !== 'undefined' ? sessionStorage : undefined)
  const safeTarget = sanitizeRecoveryTarget(options?.targetPath)
  const defaultReload =
    typeof window !== 'undefined'
      ? (target?: string) => {
          if (target) {
            window.location.assign(target)
          } else {
            window.location.reload()
          }
        }
      : undefined
  const reload = options?.reload ?? defaultReload
  const now = options?.now ?? (() => Date.now())

  if (!reload) return false

  try {
    const current = parseState(storage?.getItem(RELOAD_GUARD_KEY) ?? null)
    const timestamp = now()
    if (
      current.count >= MAX_RELOAD_ATTEMPTS ||
      (current.lastAttempt > 0 && timestamp - current.lastAttempt < RELOAD_WINDOW_MS)
    ) {
      return false
    }
    storage?.setItem(
      RELOAD_GUARD_KEY,
      JSON.stringify({ lastAttempt: timestamp, count: current.count + 1 } satisfies ReloadState)
    )
  } catch {
    // 隐私模式禁用 sessionStorage 时直接放弃自动重载，避免无限刷新
    return false
  }

  reload(safeTarget || undefined)
  return true
}

/** 挂载路由动态加载失败与 Vite preload 失败的自动恢复监听（解决双监听竞争误弹报错条） */
export function setupChunkLoadRecovery(
  router: Router,
  onUnrecoverable?: (error: unknown) => void
): void {
  let reloading = false

  const triggerRecovery = (error: unknown, targetPath?: string) => {
    if (reloading) return
    const recovered = tryRecoverFromChunkError({ targetPath })
    if (recovered) {
      reloading = true
    } else {
      onUnrecoverable?.(error)
    }
  }

  // 正常导航成功后清除重试计数
  router.afterEach(() => {
    try {
      if (typeof sessionStorage !== 'undefined') {
        sessionStorage.removeItem(RELOAD_GUARD_KEY)
      }
    } catch {
      // 忽略
    }
  })

  router.onError((error, to) => {
    if (!isChunkLoadError(error)) return
    // 路由切换时地址栏尚未变更，显式跳转目标路由 fullPath，避免 reload 误留在旧页
    triggerRecovery(error, to?.fullPath)
  })

  if (typeof window !== 'undefined') {
    window.addEventListener('vite:preloadError', event => {
      event.preventDefault()
      triggerRecovery(event.payload ?? event)
    })
  }
}
