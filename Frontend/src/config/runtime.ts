/** 部署时生成的公开配置；此文件不能包含服务端凭据。 */
export interface FrontendRuntimeConfig {
  readonly apiBaseUrl: string
  readonly releaseId: string
  readonly appVersion: string
}

interface RuntimeConfigOptions {
  development: boolean
  apiBaseUrl?: string
  configUrl?: string
  releaseId?: string
  fetchConfig?: typeof fetch
}

let runtimeConfig: FrontendRuntimeConfig | undefined

function normalizeApiBaseUrl(value: unknown): string {
  if (typeof value !== 'string' || !value.trim() || value !== value.trim()) {
    throw new Error('发布配置的 API 地址无效。')
  }

  if (value === '/api' || value === '/api/') return '/api'

  let url: URL
  try {
    url = new URL(value)
  } catch {
    throw new Error('API 地址必须为 /api 或绝对 HTTP(S) 地址。')
  }

  if (
    !/^https?:\/\//.test(value) ||
    url.username ||
    url.password ||
    url.search ||
    url.hash ||
    /[\s\\]/.test(value)
  ) {
    throw new Error('发布配置的 API 地址无效。')
  }

  return value.replace(/\/+$/, '')
}

function validateConfigUrl(configUrl: string, releaseId: string): void {
  let url: URL
  try {
    url = new URL(configUrl, 'https://runtime.invalid')
  } catch {
    throw new Error('发布配置地址无效。')
  }

  if (
    !/^(\/[^/]|https?:\/\/)/.test(configUrl) ||
    url.pathname !== `/releases/${releaseId}/config.json` ||
    url.username ||
    url.password ||
    url.search ||
    url.hash ||
    /[\s\\]/.test(configUrl)
  ) {
    throw new Error('发布配置地址必须指向当前版本的 /releases/<版本>/config.json。')
  }
}

function validateConfig(value: unknown, expectedReleaseId: string): FrontendRuntimeConfig {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw new Error('发布配置必须是 JSON 对象。')
  }

  const config = value as Record<string, unknown>
  if (config.releaseId !== expectedReleaseId) {
    throw new Error('发布配置与页面版本不匹配，请刷新页面或联系管理员。')
  }
  if (typeof config.appVersion !== 'string' || !config.appVersion.trim()) {
    throw new Error('发布配置缺少应用版本。')
  }

  return Object.freeze({
    apiBaseUrl: normalizeApiBaseUrl(config.apiBaseUrl),
    releaseId: expectedReleaseId,
    appVersion: config.appVersion,
  })
}

/** 先校验入口元信息，再加载与该入口绑定的配置；失败时禁止启动应用。 */
export async function loadRuntimeConfig(
  options: RuntimeConfigOptions
): Promise<FrontendRuntimeConfig> {
  const { development, configUrl, releaseId } = options

  if (development && !configUrl && !releaseId) {
    return Object.freeze({
      apiBaseUrl: normalizeApiBaseUrl(options.apiBaseUrl || '/api'),
      releaseId: 'development',
      appVersion: 'development',
    })
  }

  if (!configUrl || !releaseId) {
    throw new Error('页面缺少发布配置，请通过部署入口发布此版本。')
  }
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(releaseId)) {
    throw new Error('页面的发布版本标识无效。')
  }
  validateConfigUrl(configUrl, releaseId)

  const controller = new AbortController()
  const timeout = setTimeout(() => controller.abort(), 15000)
  const fetchConfig = options.fetchConfig || fetch
  try {
    let response: Response
    try {
      response = await fetchConfig(configUrl, {
        cache: 'no-store',
        credentials: 'omit',
        signal: controller.signal,
      })
    } catch {
      throw new Error('无法加载发布配置，请检查网络后刷新页面。')
    }

    if (!response.ok) {
      throw new Error(`发布配置请求失败（HTTP ${response.status}）。`)
    }
    let value: unknown
    try {
      value = await response.json()
    } catch {
      throw new Error('发布配置不是有效的 JSON。')
    }
    return validateConfig(value, releaseId)
  } finally {
    clearTimeout(timeout)
  }
}

export async function initializeRuntimeConfig(
  options: RuntimeConfigOptions
): Promise<FrontendRuntimeConfig> {
  runtimeConfig = await loadRuntimeConfig(options)
  return runtimeConfig
}

/** 应用及 API 模块仅在初始化完成之后导入，统一读取这份配置。 */
export function getRuntimeConfig(): FrontendRuntimeConfig {
  if (!runtimeConfig) throw new Error('前端运行时配置尚未加载。')
  return runtimeConfig
}
