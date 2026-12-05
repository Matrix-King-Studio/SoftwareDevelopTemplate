/** 判断负载是否为二进制/表单上传体（此类请求不适合按 JSON 序列化做默认去重） */
export const isBinaryPayload = (value: unknown): boolean => {
  if (!value || typeof value !== 'object') return false
  if (typeof FormData !== 'undefined' && value instanceof FormData) return true
  if (typeof Blob !== 'undefined' && value instanceof Blob) return true
  if (typeof ArrayBuffer !== 'undefined' && value instanceof ArrayBuffer) return true
  if (ArrayBuffer.isView(value)) return true
  return false
}

/** 对普通对象按键名排序做稳定 JSON 序列化，避免属性顺序差异导致去重/缓存 miss */
const stableStringify = (value: unknown): string => {
  if (value === undefined || value === null) return ''
  if (typeof value === 'string') return value
  if (typeof URLSearchParams !== 'undefined' && value instanceof URLSearchParams) {
    return value.toString()
  }

  const seen = new WeakSet<object>()
  const normalize = (node: unknown): unknown => {
    if (!node || typeof node !== 'object') return node
    if (seen.has(node)) return '[Circular]'
    seen.add(node)
    if (Array.isArray(node)) return node.map(normalize)
    const sorted: Record<string, unknown> = {}
    for (const key of Object.keys(node as Record<string, unknown>).sort()) {
      sorted[key] = normalize((node as Record<string, unknown>)[key])
    }
    return sorted
  }

  try {
    return JSON.stringify(normalize(value))
  } catch {
    return String(value)
  }
}

/** 生成请求唯一键（用于去重和缓存），同时纳入 params 与 data */
export const generateRequestKey = (
  url: string,
  method: string,
  params?: unknown,
  data?: unknown
): string => {
  const paramsStr = stableStringify(params)
  const dataStr = data !== undefined ? stableStringify(data) : ''
  return `${method.toUpperCase()}_${url}_${paramsStr}_${dataStr}`
}

/** 生成链路追踪 ID（注入请求头 X-Trace-Id，便于前后端日志关联） */
export const generateTraceId = (): string => {
  return `${Date.now()}-${Math.random().toString(36).substring(2, 9)}`
}
