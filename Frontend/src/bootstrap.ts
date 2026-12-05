import { createApp } from 'vue'
import { createPinia } from 'pinia'
import './style.css'
import App from './App.vue'
import router from './router/index'
import { setupRouterGuards } from './router/guards'
import { setupChunkLoadRecovery } from './router/chunk-recovery'
import { useAccountStore } from './stores/account'
import { ensureCacheCleanupStarted } from './utils/request-cache'
import { installGlobalErrorMonitor } from './utils/error-monitor'
import { message } from './utils/message'

const app = createApp(App)
const pinia = createPinia()

// 安装全局 Vue 与浏览器未捕获异常边界
installGlobalErrorMonitor(app)

app.use(pinia)

// 初始化认证状态（恢复 localStorage 并建立多标签页登录态同步）
const accountStore = useAccountStore()
accountStore.initializeAuth()

// 挂载全局路由守卫与发版后 Chunk 加载失败自动恢复（传入 roles 闭环前端 RBAC）
setupRouterGuards(router, () => ({
  isAuthenticated: accountStore.isLoggedIn,
  roles: accountStore.userInfo?.roles ?? [],
}))
setupChunkLoadRecovery(router, () => {
  message.error('应用已发布新版本，请手动刷新页面后重试')
})

// 启动 GET 请求缓存的定时清理
ensureCacheCleanupStarted()

app.use(router)
app.mount('#app')
