import { createApp } from 'vue'
import { createPinia } from 'pinia'
import './style.css'
import App from './App.vue'
import router from './router/index'
import { setupRouterGuards } from './router/guards'
import { setupChunkLoadRecovery } from './router/chunk-recovery'
import { useAccountStore } from './stores/account'
import { ensureCacheCleanupStarted } from './api/core/request-cache'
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

// 已登录状态下后台向服务端校验最新用户信息与 roles，避免长期盲信 localStorage 缓存
if (accountStore.isLoggedIn) {
  void accountStore.fetchUserInfo()
}

// 挂载全局路由守卫与发版后 Chunk 加载失败自动恢复（传入 roles 闭环前端 RBAC）
setupRouterGuards(
  router,
  () => ({
    isAuthenticated: accountStore.isLoggedIn,
    roles: accountStore.userInfo?.roles ?? [],
  }),
  import.meta.env.VITE_APP_TITLE || 'AppTemplate'
)
setupChunkLoadRecovery(router, () => {
  message.error('应用已发布新版本，请手动刷新页面后重试')
})

// 启动 GET 请求缓存的定时清理
ensureCacheCleanupStarted()

app.use(router)
app.mount('#app')
