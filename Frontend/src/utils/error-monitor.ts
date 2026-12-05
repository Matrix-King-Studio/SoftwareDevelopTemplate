import type { App } from 'vue'
import { ApiError, ErrorType } from '@/types/error'
import { getRuntimeConfig } from '@/config/runtime'

export type FrontendErrorSource = 'vue' | 'window' | 'unhandledrejection' | 'manual'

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

let customReporter: ErrorReporter | null = null
let globalListenersInstalled = false

/** 注册外部监控上报器（例如接入 Sentry、阿里云 ARMS 或自研日志网关） */
export function setErrorReporter(reporter: ErrorReporter | null): void {
  customReporter = reporter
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
  const url = typeof window !== 'undefined' ? window.location.href : ''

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

/** 上报一条前端异常事件（主动过滤正常的请求取消事件） */
export function reportFrontendError(
  error: unknown,
  source: FrontendErrorSource = 'manual',
  componentInfo?: string
): FrontendErrorEvent | null {
  if (error instanceof ApiError && error.type === ErrorType.CANCEL_ERROR) {
    return null
  }

  const event = buildFrontendErrorEvent(error, source, componentInfo)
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

/** 为 Vue 应用与浏览器全局环境挂载统一错误边界 */
export function installGlobalErrorMonitor(app: App): void {
  app.config.errorHandler = (error, _instance, info) => {
    reportFrontendError(error, 'vue', info)
  }

  if (globalListenersInstalled || typeof window === 'undefined') {
    return
  }
  globalListenersInstalled = true

  window.addEventListener('error', event => {
    reportFrontendError(event.error ?? event.message, 'window')
  })

  window.addEventListener('unhandledrejection', event => {
    reportFrontendError(event.reason, 'unhandledrejection')
  })
}
