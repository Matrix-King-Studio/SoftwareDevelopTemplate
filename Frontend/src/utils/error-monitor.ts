import type { App } from 'vue'
import { ApiError, ErrorType } from '@/types/error'
import { getRuntimeConfig } from '@/config/runtime'

export type FrontendErrorSource = 'vue' | 'window' | 'resource' | 'unhandledrejection' | 'manual'

export interface FrontendErrorEvent {
  source: FrontendErrorSource
  message: string
  stack?: string
  componentInfo?: string
  requestId?: string
  errorCode?: string
  releaseId: string
  appVersion: string
  url: string
  timestamp: string
}

export type ErrorReporter = (event: FrontendErrorEvent) => void

const SENSITIVE_QUERY_KEYS = [
  'token',
  'reset_token',
  'access_token',
  'refresh_token',
  'code',
  'secret',
  'password',
]
const DEDUP_WINDOW_MS = 60_000
const MAX_DEDUP_ENTRIES = 100

let customReporter: ErrorReporter | null = null
let globalListenersInstalled = false
const recentFingerprints = new Map<string, number>()

/** 注册外部监控上报器（例如接入 Sentry、阿里云 ARMS 或自研日志网关） */
export function setErrorReporter(reporter: ErrorReporter | null): void {
  customReporter = reporter
}

/** 重置前端错误去重冷却表（仅供单测使用） */
export function resetErrorMonitorDedup(): void {
  recentFingerprints.clear()
}

/** 构造基于 sendBeacon / fetch(keepalive) 的轻量级生产上报器 */
export function createBeaconErrorReporter(endpoint: string): ErrorReporter {
  return event => {
    const payload = JSON.stringify(event)
    if (typeof navigator !== 'undefined' && typeof navigator.sendBeacon === 'function') {
      const blob = new Blob([payload], { type: 'application/json' })
      if (navigator.sendBeacon(endpoint, blob)) {
        return
      }
    }
    if (typeof fetch === 'function') {
      void fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: payload,
        keepalive: true,
      }).catch(() => undefined)
    }
  }
}

/** 脱敏 URL 中的敏感 Query 参数（如 reset_token / token / code），避免通过监控外泄凭证 */
export function sanitizeUrlForMonitor(rawUrl: string): string {
  if (!rawUrl) return ''
  try {
    const parsed = new URL(rawUrl)
    for (const key of Array.from(parsed.searchParams.keys())) {
      const lowered = key.toLowerCase()
      if (SENSITIVE_QUERY_KEYS.some(sensitive => lowered.includes(sensitive))) {
        parsed.searchParams.set(key, '***')
      }
    }
    return parsed.toString()
  } catch {
    return rawUrl.split('?')[0] || ''
  }
}

const isRateLimited = (fingerprint: string): boolean => {
  const now = Date.now()
  const expiresAt = recentFingerprints.get(fingerprint)
  if (expiresAt !== undefined && expiresAt > now) {
    return true
  }
  if (recentFingerprints.size >= MAX_DEDUP_ENTRIES) {
    for (const [key, exp] of recentFingerprints.entries()) {
      if (exp <= now) recentFingerprints.delete(key)
    }
    if (recentFingerprints.size >= MAX_DEDUP_ENTRIES) {
      const oldest = recentFingerprints.keys().next().value
      if (oldest) recentFingerprints.delete(oldest)
    }
  }
  recentFingerprints.set(fingerprint, now + DEDUP_WINDOW_MS)
  return false
}

/** 将任意未知异常规范化为可序列化、带版本与链路 ID 的监控事件 */
export function buildFrontendErrorEvent(
  error: unknown,
  source: FrontendErrorSource,
  componentInfo?: string
): FrontendErrorEvent {
  let releaseId = 'unknown'
  let appVersion = 'unknown'
  try {
    const runtime = getRuntimeConfig()
    releaseId = runtime.releaseId
    appVersion = runtime.appVersion
  } catch {
    // 启动早期未加载运行时配置时保持 unknown
  }

  const message =
    error instanceof Error
      ? error.message || error.name
      : typeof error === 'string'
        ? error
        : '未知前端异常'
  const stack = error instanceof Error ? error.stack : undefined
  const requestId = error instanceof ApiError ? error.requestId : undefined
  const errorCode = error instanceof ApiError ? error.errorCode : undefined
  const url = typeof window !== 'undefined' ? sanitizeUrlForMonitor(window.location.href) : ''

  return {
    source,
    message,
    stack,
    componentInfo,
    requestId,
    errorCode,
    releaseId,
    appVersion,
    url,
    timestamp: new Date().toISOString(),
  }
}

/** 上报一条前端异常事件（主动过滤正常取消事件，并对同指纹做 60s 去重防风暴） */
export function reportFrontendError(
  error: unknown,
  source: FrontendErrorSource = 'manual',
  componentInfo?: string
): FrontendErrorEvent | null {
  if (error instanceof ApiError && error.type === ErrorType.CANCEL_ERROR) {
    return null
  }

  const event = buildFrontendErrorEvent(error, source, componentInfo)
  const fingerprint = `${event.source}:${event.errorCode ?? ''}:${event.message.slice(0, 120)}`
  if (isRateLimited(fingerprint)) {
    return null
  }

  if (customReporter) {
    try {
      customReporter(event)
    } catch (reporterError) {
      console.error('[ErrorMonitor] 上报器执行失败:', reporterError)
    }
  } else {
    console.error('[FrontendError]', event)
  }
  return event
}

/** 为 Vue 应用与浏览器全局环境挂载统一错误边界（使用捕获阶段覆盖静态资源加载失败） */
export function installGlobalErrorMonitor(app: App): void {
  app.config.errorHandler = (error, _instance, info) => {
    reportFrontendError(error, 'vue', info)
  }

  if (globalListenersInstalled || typeof window === 'undefined') {
    return
  }
  globalListenersInstalled = true

  window.addEventListener(
    'error',
    (event: Event) => {
      if (event instanceof ErrorEvent) {
        reportFrontendError(event.error ?? event.message, 'window')
        return
      }
      const target = event.target as HTMLElement | null
      if (
        target &&
        (target.tagName === 'SCRIPT' || target.tagName === 'LINK' || target.tagName === 'IMG')
      ) {
        const resourceUrl =
          (target as HTMLScriptElement).src || (target as HTMLLinkElement).href || 'unknown'
        reportFrontendError(
          `Resource load failed <${target.tagName.toLowerCase()}>: ${sanitizeUrlForMonitor(resourceUrl)}`,
          'resource'
        )
      }
    },
    true
  )

  window.addEventListener('unhandledrejection', event => {
    reportFrontendError(event.reason, 'unhandledrejection')
  })
}
