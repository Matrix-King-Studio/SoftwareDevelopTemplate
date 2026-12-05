import type { Router } from 'vue-router'

const RELOAD_GUARD_KEY = 'apptemplate:chunk-reload-attempted'
const RELOAD_WINDOW_MS = 30_000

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
}

/**
 * 尝试自动刷新页面以拉取最新发版入口（30 秒内最多刷新一次，防止死循环）
 */
export function tryRecoverFromChunkError(options?: {
  storage?: RecoveryStorage
  reload?: () => void
  now?: () => number
}): boolean {
  const storage =
    options?.storage ?? (typeof sessionStorage !== 'undefined' ? sessionStorage : undefined)
  const reload =
    options?.reload ?? (typeof window !== 'undefined' ? () => window.location.reload() : undefined)
  const now = options?.now ?? (() => Date.now())

  if (!reload) return false

  try {
    const lastAttemptRaw = storage?.getItem(RELOAD_GUARD_KEY)
    const lastAttempt = lastAttemptRaw ? Number(lastAttemptRaw) : 0
    if (lastAttempt > 0 && Number.isFinite(lastAttempt) && now() - lastAttempt < RELOAD_WINDOW_MS) {
      return false
    }
    storage?.setItem(RELOAD_GUARD_KEY, String(now()))
  } catch {
    // 隐私模式禁用 sessionStorage 时直接放弃自动重载，避免无限刷新
    return false
  }

  reload()
  return true
}

/** 挂载路由动态加载失败与 Vite preload 失败的自动恢复监听 */
export function setupChunkLoadRecovery(
  router: Router,
  onUnrecoverable?: (error: unknown) => void
): void {
  const handleFailure = (error: unknown) => {
    if (!isChunkLoadError(error)) return
    const recovered = tryRecoverFromChunkError()
    if (!recovered) {
      onUnrecoverable?.(error)
    }
  }

  router.onError(error => {
    handleFailure(error)
  })

  if (typeof window !== 'undefined') {
    window.addEventListener('vite:preloadError', event => {
      event.preventDefault()
      const recovered = tryRecoverFromChunkError()
      if (!recovered) {
        onUnrecoverable?.(event.payload ?? event)
      }
    })
  }
}
