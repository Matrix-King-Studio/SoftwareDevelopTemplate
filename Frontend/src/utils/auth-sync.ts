import { STORAGE_KEYS } from '@/config/api'

export type AuthSyncEventType = 'login' | 'logout' | 'token-refreshed'

export interface AuthSyncMessage {
  type: AuthSyncEventType
  timestamp: number
  eventId?: string
}

const CHANNEL_NAME = 'apptemplate:auth-sync'
const DEDUP_WINDOW_MS = 300

/**
 * 跨标签页登录态同步器
 *
 * 同时兼容 BroadcastChannel（同源实时广播）与 storage 事件（兜底兼容），
 * 内置短窗口事件去重，避免同一操作在 BroadcastChannel + storage 双通道重复触发回调。
 */
export function createAuthTabSync(onEvent: (event: AuthSyncMessage) => void) {
  let channel: BroadcastChannel | null = null
  let lastType: AuthSyncEventType | null = null
  let lastTimestamp = 0
  const seenIds = new Set<string>()

  const emitOnce = (message: AuthSyncMessage) => {
    const now = Date.now()
    if (message.eventId) {
      if (seenIds.has(message.eventId)) return
      seenIds.add(message.eventId)
      if (seenIds.size > 50) {
        const first = seenIds.values().next().value
        if (first) seenIds.delete(first)
      }
    }
    if (lastType === message.type && now - lastTimestamp < DEDUP_WINDOW_MS) {
      return
    }
    lastType = message.type
    lastTimestamp = now
    onEvent(message)
  }

  if (typeof BroadcastChannel !== 'undefined') {
    channel = new BroadcastChannel(CHANNEL_NAME)
    channel.addEventListener('message', event => {
      const data = event.data as Partial<AuthSyncMessage> | null
      if (data && typeof data.type === 'string') {
        emitOnce({
          type: data.type as AuthSyncEventType,
          timestamp: typeof data.timestamp === 'number' ? data.timestamp : Date.now(),
          eventId: typeof data.eventId === 'string' ? data.eventId : undefined,
        })
      }
    })
  }

  const handleStorage = (event: StorageEvent) => {
    if (event.key !== STORAGE_KEYS.AUTH_TOKEN && event.key !== null) {
      return
    }
    if (!event.newValue) {
      emitOnce({ type: 'logout', timestamp: Date.now() })
    } else if (!event.oldValue) {
      emitOnce({ type: 'login', timestamp: Date.now() })
    } else if (event.newValue !== event.oldValue) {
      emitOnce({ type: 'token-refreshed', timestamp: Date.now() })
    }
  }

  if (typeof window !== 'undefined') {
    window.addEventListener('storage', handleStorage)
  }

  return {
    broadcast(type: AuthSyncEventType): void {
      const eventId = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
      channel?.postMessage({ type, timestamp: Date.now(), eventId } satisfies AuthSyncMessage)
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
