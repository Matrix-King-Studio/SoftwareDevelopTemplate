/** 判断负载是否为二进制/表单上传体（此类请求不适合按 JSON 序列化做默认去重） */
export const isBinaryPayload = (value: unknown): boolean => {
  if (!value || typeof value !== 'object') return false
  if (typeof FormData !== 'undefined' && value instanceof FormData) return true
  if (typeof Blob !== 'undefined' && value instanceof Blob) return true
  if (typeof ArrayBuffer !== 'undefined' && value instanceof ArrayBuffer) return true
  if (ArrayBuffer.isView(value)) return true
  return false
}

/** 对对象按键名排序做稳定序列化（正确区分 Date/RegExp/Map/Set 与 URLSearchParams） */
const stableStringify = (value: unknown): string => {
  if (value === undefined || value === null) return ''
  if (typeof value === 'string') return value
  if (typeof URLSearchParams !== 'undefined' && value instanceof URLSearchParams) {
    const sorted = new URLSearchParams(
      Array.from(value.entries()).sort(([a], [b]) => a.localeCompare(b))
    )
    return sorted.toString()
  }

  const seen = new WeakSet<object>()
  const normalize = (node: unknown): unknown => {
    if (!node || typeof node !== 'object') return node
    if (node instanceof Date)
      return { $date: Number.isNaN(node.getTime()) ? 'Invalid' : node.toISOString() }
    if (node instanceof RegExp) return { $regexp: `${node.source}/${node.flags}` }
    if (seen.has(node)) return '[Circular]'
    seen.add(node)
    if (Array.isArray(node)) return node.map(normalize)
    if (node instanceof Set) {
      return { $set: Array.from(node.values()).map(normalize) }
    }
    if (node instanceof Map) {
      const entries = Array.from(node.entries())
        .map(([k, v]) => [String(k), normalize(v)] as const)
        .sort(([a], [b]) => a.localeCompare(b))
      return { $map: entries }
    }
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

/** 生成高熵链路追踪 ID（优先使用 crypto.randomUUID，注入请求头 X-Trace-Id） */
export const generateTraceId = (): string => {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID().replace(/-/g, '')
  }
  return `${Date.now().toString(36)}-${Math.random().toString(36).substring(2, 12)}`
}
