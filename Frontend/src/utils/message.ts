import { ApiError } from '@/types/error'

export type ToastType = 'success' | 'error' | 'warning' | 'info'

const TOAST_CONTAINER_ID = 'app-toast-container'
const DEFAULT_DURATION_MS = 3000

const activeToasts = new Map<string, { el: HTMLElement; timer: ReturnType<typeof setTimeout> }>()

const ensureContainer = (): HTMLElement | null => {
  if (typeof document === 'undefined' || !document.body) return null
  let container = document.getElementById(TOAST_CONTAINER_ID)
  if (!container) {
    container = document.createElement('div')
    container.id = TOAST_CONTAINER_ID
    container.className = 'app-toast-container'
    container.setAttribute('aria-live', 'polite')
    document.body.appendChild(container)
  }
  return container
}

const showToast = (type: ToastType, content: string, duration = DEFAULT_DURATION_MS): void => {
  const container = ensureContainer()
  if (!container) return

  const key = `${type}:${content}`
  const existing = activeToasts.get(key)
  if (existing) {
    clearTimeout(existing.timer)
    existing.timer = setTimeout(() => {
      existing.el.remove()
      activeToasts.delete(key)
    }, duration)
    return
  }

  const el = document.createElement('div')
  el.className = `app-toast app-toast--${type}`
  el.setAttribute('role', type === 'error' ? 'alert' : 'status')
  el.textContent = content
  container.appendChild(el)

  const timer = setTimeout(() => {
    el.remove()
    activeToasts.delete(key)
  }, duration)
  activeToasts.set(key, { el, timer })
}

/** 全局轻量消息提示集合（零外部 UI 库依赖，文本走 textContent 防 XSS） */
export const message = {
  success(content: string) {
    showToast('success', content)
  },
  error(content: string) {
    showToast('error', content)
  },
  warning(content: string) {
    showToast('warning', content)
  },
  info(content: string) {
    showToast('info', content)
  },
}

/**
 * 从接口异常中提取适合展示给用户的提示文案。
 * 当发生 5xx 服务端异常且携带后端 requestId 时，自动附带排查号方便用户截图反馈。
 */
export function getFeedbackMessage(error: unknown, fallback: string): string {
  const baseMessage = error instanceof Error && error.message ? error.message : fallback
  if (error instanceof ApiError && error.requestId && error.status && error.status >= 500) {
    return `${baseMessage}（排查号：${error.requestId}）`
  }
  return baseMessage
}
