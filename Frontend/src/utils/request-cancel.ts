import { generateRequestKey } from '@/utils/request-helpers'
import type { DedupStrategy } from '@/api/core/request-config'

export interface PendingRequestRegistration {
  requestKey: string
  controller: AbortController
  /** 仅当本请求被登记为当前活跃请求时为 true（reject-new 拒绝的新请求为 false） */
  registered: boolean
}

/**
 * 请求去重 / 取消管理器
 *
 * 基于 AbortController，对“相同 URL + method + params + data”的请求做去重：
 * - cancel-old：取消旧请求，发送新请求（默认，适合搜索联想等场景）
 * - reject-new：已有相同请求进行中时，拒绝新请求（适合防止表单重复提交）
 *
 * 清理时严格校验 controller 引用一致性，避免被取消的旧请求或被拒绝的新请求误删活跃请求。
 */
class CancelManager {
  private pendingRequests = new Map<string, AbortController>()

  /** 添加请求，返回去重键与控制器，根据策略取消旧请求或拒绝新请求 */
  addPendingRequest(
    url: string,
    method: string,
    params?: unknown,
    strategy: DedupStrategy = 'cancel-old',
    data?: unknown
  ): PendingRequestRegistration {
    const requestKey = generateRequestKey(url, method, params, data)

    if (strategy === 'reject-new' && this.pendingRequests.has(requestKey)) {
      const controller = new AbortController()
      controller.abort('请求已取消：重复请求（reject-new）')
      return { requestKey, controller, registered: false }
    }

    // cancel-old：取消旧请求，登记新请求
    this.removePendingRequest(requestKey)

    const controller = new AbortController()
    this.pendingRequests.set(requestKey, controller)
    return { requestKey, controller, registered: true }
  }

  /** 取消并移除指定请求 */
  removePendingRequest(requestKey: string): void {
    const controller = this.pendingRequests.get(requestKey)
    if (controller) {
      this.pendingRequests.delete(requestKey)
      controller.abort('请求已取消：重复请求')
    }
  }

  /** 取消所有请求（路由切换时调用） */
  cancelAllRequests(reason = '页面切换，取消所有请求'): void {
    const controllers = Array.from(this.pendingRequests.values())
    this.pendingRequests.clear()
    controllers.forEach(controller => {
      controller.abort(reason)
    })
  }

  /** 按已记录的去重键和控制器精确清理，避免误删同 key 的其他活跃请求 */
  clearByKey(requestKey: string, controller?: AbortController): void {
    if (!controller || this.pendingRequests.get(requestKey) === controller) {
      this.pendingRequests.delete(requestKey)
    }
  }

  /** 兼容方法：按 URL + method + 参数清理已完成的请求 */
  clearRequest(
    url: string,
    method: string,
    params?: unknown,
    data?: unknown,
    controller?: AbortController
  ): void {
    const requestKey = generateRequestKey(url, method, params, data)
    this.clearByKey(requestKey, controller)
  }

  /** 检查请求是否正在进行 */
  isPending(url: string, method: string, params?: unknown, data?: unknown): boolean {
    const requestKey = generateRequestKey(url, method, params, data)
    return this.pendingRequests.has(requestKey)
  }
}

export const cancelManager = new CancelManager()
