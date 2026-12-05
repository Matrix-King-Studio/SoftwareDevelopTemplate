import type { AxiosRequestConfig } from 'axios'
import type { CacheConfig } from '@/utils/request-cache'

/** 去重策略：cancel-old 取消旧请求（读接口默认），reject-new 拒绝新请求（写接口默认防重复提交） */
export type DedupStrategy = 'cancel-old' | 'reject-new'

/**
 * 扩展的请求配置
 *
 * 在 AxiosRequestConfig 基础上增加项目请求层自定义的控制项。
 */
export interface RequestConfig extends AxiosRequestConfig {
  /** 是否跳过认证（登录/注册等匿名接口设为 true） */
  skipAuth?: boolean
  /** 是否跳过 Trace ID 注入 */
  skipTraceId?: boolean
  /** 是否启用请求去重（默认开启），可指定策略 */
  enableDedup?: boolean | DedupStrategy
  /** 路由切换时是否自动取消本请求（默认 true；登出/全局拉取/埋点上报应设为 false） */
  cancelOnRouteChange?: boolean
  /** 是否跳过 Token 刷新等待 */
  skipTokenRefresh?: boolean
  /** 写操作成功后自动失效匹配的 GET 读缓存（URL 前缀或正则） */
  invalidateCache?: string | RegExp | (string | RegExp)[]
  /** 是否已在 refresh 后重试过（内部标记，勿手动设置） */
  _retryAfterRefresh?: boolean
  /** 是否跳过去重冲突一次（内部标记，刷新重试时使用，仍保留路由取消管控） */
  _skipDedupOnce?: boolean
  /** 保存调用方原始 AbortSignal，供 401 刷新重放时恢复取消感知 */
  _externalSignal?: AbortSignal
  /** 请求结束时清理合并信号监听器，防内存泄漏 */
  _signalCleanup?: () => void
  /** 请求去重键（内部标记，确保请求发出与返回清理使用同一键） */
  _dedupKey?: string
  /** 请求去重控制器（内部标记，防止并发完成时误删新请求） */
  _dedupController?: AbortController
  /** GET 请求缓存配置 */
  cache?: CacheConfig
}
