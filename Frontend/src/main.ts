import { initializeRuntimeConfig } from './config/runtime'

async function start(): Promise<void> {
  await initializeRuntimeConfig({
    development: import.meta.env.DEV,
    apiBaseUrl: import.meta.env.VITE_API_BASE_URL,
    configUrl: document.querySelector<HTMLMetaElement>('meta[name="apptemplate-config"]')?.content,
    releaseId: document.querySelector<HTMLMetaElement>('meta[name="apptemplate-release"]')?.content,
  })

  // 配置加载后才导入应用，避免 Axios 单例提前读取构建时的 API 地址。
  await import('./bootstrap')
}

void start().catch(error => {
  console.error('AppTemplate 启动失败:', error)
  const root = document.getElementById('app')
  if (!root) return

  const heading = document.createElement('h1')
  heading.textContent = 'AppTemplate 暂时无法启动'
  const detail = document.createElement('p')
  detail.textContent = error instanceof Error ? error.message : '请刷新页面或联系管理员。'
  root.setAttribute('role', 'alert')
  root.replaceChildren(heading, detail)
})
