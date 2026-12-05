import { ElMessage, type MessageOptions } from 'element-plus'
import 'element-plus/es/components/message/style/css'
import { ApiError } from '@/types/error'

type MessageContent = NonNullable<MessageOptions['message']>

/** 统一消息提示配置，避免各页面重复设置 Element Plus Message 行为 */
const baseMessageOptions = {
  duration: 3000,
  grouping: true,
} satisfies Partial<MessageOptions>

/** 全局消息提示方法集合 */
export const message = {
  /** 展示成功反馈 */
  success(content: MessageContent) {
    return ElMessage.success({ ...baseMessageOptions, message: content })
  },

  /** 展示错误反馈 */
  error(content: MessageContent) {
    return ElMessage.error({ ...baseMessageOptions, message: content })
  },

  /** 展示警告反馈 */
  warning(content: MessageContent) {
    return ElMessage.warning({ ...baseMessageOptions, message: content })
  },

  /** 展示普通信息反馈 */
  info(content: MessageContent) {
    return ElMessage.info({ ...baseMessageOptions, message: content })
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
