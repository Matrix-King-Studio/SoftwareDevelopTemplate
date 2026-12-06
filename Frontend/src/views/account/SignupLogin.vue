<template>
  <div class="auth-page">
    <div class="auth-card">
      <div class="auth-hero">
        <p class="hero-kicker">AppTemplate</p>
        <h2>{{ activeTab === 'login' ? '欢迎回来' : '创建新账号' }}</h2>
        <p>
          {{
            activeTab === 'login'
              ? '登录后继续使用 AppTemplate。'
              : '注册 AppTemplate 账号，开始你的探索。'
          }}
        </p>
      </div>

      <div class="auth-tabs" role="tablist" aria-label="登录注册切换">
        <button
          id="tab-login"
          type="button"
          role="tab"
          :aria-selected="activeTab === 'login'"
          aria-controls="panel-login"
          class="tab-button"
          :class="{ active: activeTab === 'login' }"
          @click="switchTab('login')"
        >
          登录
        </button>
        <button
          id="tab-register"
          type="button"
          role="tab"
          :aria-selected="activeTab === 'register'"
          aria-controls="panel-register"
          class="tab-button"
          :class="{ active: activeTab === 'register' }"
          @click="switchTab('register')"
        >
          注册
        </button>
      </div>

      <div class="auth-form">
        <div v-if="noticeBanner" class="auth-notice" role="status">
          {{ noticeBanner }}
        </div>
        <transition name="fade-slide" mode="out-in">
          <div
            v-if="activeTab === 'login'"
            id="panel-login"
            key="login"
            role="tabpanel"
            aria-labelledby="tab-login"
          >
            <LoginForm @login-success="handleLoginSuccess" />
          </div>
          <div
            v-else
            id="panel-register"
            key="register"
            role="tabpanel"
            aria-labelledby="tab-register"
          >
            <RegisterForm @register-success="handleRegisterSuccess" />
          </div>
        </transition>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import LoginForm from '@/components/account/LoginForm.vue'
import RegisterForm from '@/components/account/RegisterForm.vue'
import { sanitizeRedirect } from '@/router/guards'
import { message } from '@/utils/message'

const route = useRoute()
const router = useRouter()
const activeTab = ref<'login' | 'register'>('login')

const REASON_MESSAGES: Record<string, string> = {
  expired: '登录已过期，请重新登录',
  revoked: '登录状态已失效或已在其他设备退出，请重新登录',
}

const noticeBanner = computed(() => {
  const reason = typeof route.query.reason === 'string' ? route.query.reason : ''
  return REASON_MESSAGES[reason] || ''
})

const switchTab = (tab: 'login' | 'register') => {
  activeTab.value = tab
}

const handleLoginSuccess = () => {
  // 登录成功后的跳转逻辑已在 LoginForm 内处理
}

const handleRegisterSuccess = async () => {
  message.success('注册成功，已自动登录')
  const safeRedirect = sanitizeRedirect(route.query.redirect)
  await router.replace(safeRedirect)
}
</script>

<style scoped>
.auth-page {
  min-height: calc(100vh - 84px);
  display: grid;
  place-items: center;
  padding: clamp(1.2rem, 2.7vw, 2.4rem) var(--spacing-lg);
}

.auth-card {
  width: min(980px, 100%);
  border: 1px solid var(--color-border);
  border-radius: 20px;
  background-color: rgba(255, 255, 255, 0.94);
  box-shadow: var(--shadow-lg);
  overflow: hidden;
  display: grid;
  grid-template-columns: minmax(280px, 1fr) minmax(300px, 1fr);
  position: relative;
}

.auth-card::before,
.auth-card::after {
  content: '';
  position: absolute;
  border-radius: 50%;
  pointer-events: none;
}

.auth-card::before {
  width: 280px;
  height: 280px;
  left: -130px;
  top: -140px;
  background: radial-gradient(circle, rgba(15, 104, 216, 0.2), transparent 70%);
}

.auth-card::after {
  width: 220px;
  height: 220px;
  right: -110px;
  bottom: -110px;
  background: radial-gradient(circle, rgba(23, 156, 61, 0.16), transparent 72%);
}

.auth-hero {
  background: linear-gradient(145deg, #0f68d8, #0b89ab);
  color: #fff;
  padding: clamp(1.5rem, 3vw, 2.2rem);
  position: relative;
  z-index: 1;
}

.hero-kicker {
  margin: 0;
  font-size: 0.86rem;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  opacity: 0.88;
}

.auth-hero h2 {
  margin: 0.5rem 0 0;
  font-size: clamp(1.7rem, 3.3vw, 2.3rem);
  line-height: 1.2;
}

.auth-hero p {
  margin: 0.9rem 0 0;
  max-width: 28ch;
  color: rgba(255, 255, 255, 0.9);
}

.auth-tabs {
  display: flex;
  border-bottom: 1px solid var(--color-border);
  background-color: #f6f8fc;
}

.auth-notice {
  margin-bottom: var(--spacing-md);
  padding: 0.65rem 0.9rem;
  border-radius: var(--border-radius-md);
  background-color: #fffbe6;
  border: 1px solid #ffe58f;
  color: #ad6800;
  font-size: 0.9rem;
}

.tab-button {
  flex: 1;
  border: none;
  background: transparent;
  padding: 0.8rem;
  cursor: pointer;
  color: var(--color-text-secondary);
  font-weight: var(--font-weight-medium);
  transition: all var(--transition-fast);
}

.tab-button:hover {
  color: var(--color-primary);
  background-color: rgba(15, 104, 216, 0.06);
}

.tab-button.active {
  color: var(--color-primary);
  background-color: #fff;
  box-shadow: inset 0 -2px 0 var(--color-primary);
}

.auth-form {
  grid-column: 2;
  grid-row: 1 / span 2;
  padding: clamp(1.1rem, 2.4vw, 1.7rem);
  position: relative;
  z-index: 1;
}

.fade-slide-enter-active,
.fade-slide-leave-active {
  transition: all var(--transition-normal);
}

.fade-slide-enter-from,
.fade-slide-leave-to {
  opacity: 0;
  transform: translateY(5px);
}

@media (max-width: 900px) {
  .auth-page {
    min-height: auto;
    padding: var(--spacing-lg) var(--spacing-md);
  }

  .auth-card {
    grid-template-columns: 1fr;
  }

  .auth-tabs {
    grid-column: 1;
    grid-row: 2;
  }

  .auth-form {
    grid-column: 1;
    grid-row: 3;
  }
}
</style>
