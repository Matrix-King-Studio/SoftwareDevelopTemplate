import { STORAGE_KEYS } from '@/config/api'

export type AuthSyncEventType = 'login' | 'logout' | 'token-refreshed'

export interface AuthSyncMessage {
  type: AuthSyncEventType
  timestamp: number
}

const CHANNEL_NAME = 'apptemplate:auth-sync'

/**
 * 跨标签页登录态同步器
 *
 * 同时兼容 BroadcastChannel（同源实时广播）与 storage 事件（兜底兼容），
 * 确保在任意标签页登录、刷新令牌或登出时，其他标签页的内存状态与缓存立刻对齐。
 */
export function createAuthTabSync(onEvent: (event: AuthSyncMessage) => void) {
  let channel: BroadcastChannel | null = null

  if (typeof BroadcastChannel !== 'undefined') {
    channel = new BroadcastChannel(CHANNEL_NAME)
    channel.addEventListener('message', event => {
      const data = event.data as Partial<AuthSyncMessage> | null
      if (data && typeof data.type === 'string') {
        onEvent({
          type: data.type as AuthSyncEventType,
          timestamp: typeof data.timestamp === 'number' ? data.timestamp : Date.now(),
        })
      }
    })
  }

  const handleStorage = (event: StorageEvent) => {
    if (event.key !== STORAGE_KEYS.AUTH_TOKEN && event.key !== null) {
      return
    }
    if (!event.newValue) {
      onEvent({ type: 'logout', timestamp: Date.now() })
    } else if (!event.oldValue) {
      onEvent({ type: 'login', timestamp: Date.now() })
    } else if (event.newValue !== event.oldValue) {
      onEvent({ type: 'token-refreshed', timestamp: Date.now() })
    }
  }

  if (typeof window !== 'undefined') {
    window.addEventListener('storage', handleStorage)
  }

  return {
    broadcast(type: AuthSyncEventType): void {
      channel?.postMessage({ type, timestamp: Date.now() } satisfies AuthSyncMessage)
    },
    dispose(): void {
      channel?.close()
      channel = null
      if (typeof window !== 'undefined') {
        window.removeEventListener('storage', handleStorage)
      }
    },
  }
}
