<template>
  <section class="status-page" role="alert">
    <div class="status-card">
      <p class="status-code">403</p>
      <h1>无权限访问该页面</h1>
      <p class="status-desc">当前账号缺少访问该资源所需的权限，请联系管理员或切换账号。</p>
      <div class="status-actions">
        <RouterLink to="/" class="action-primary">返回首页</RouterLink>
        <button type="button" class="action-secondary" @click="handleSwitchAccount">
          切换账号
        </button>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { RouterLink, useRouter } from 'vue-router'
import { useAccountStore } from '@/stores/account'

const router = useRouter()
const accountStore = useAccountStore()

const handleSwitchAccount = async () => {
  await accountStore.logout()
  await router.replace('/signup_login')
}
</script>

<style scoped>
.status-page {
  min-height: calc(100vh - 84px);
  display: grid;
  place-items: center;
  padding: var(--spacing-lg);
}

.status-card {
  width: min(520px, 100%);
  padding: 2.2rem 2rem;
  border-radius: 18px;
  border: 1px solid var(--color-border);
  background: rgba(255, 255, 255, 0.94);
  box-shadow: var(--shadow-lg);
  text-align: center;
}

.status-code {
  margin: 0;
  font-size: 3.2rem;
  font-weight: var(--font-weight-bold);
  color: var(--color-error);
  line-height: 1;
}

.status-card h1 {
  margin: 0.9rem 0 0.5rem;
  font-size: 1.45rem;
  color: var(--color-text-primary);
}

.status-desc {
  margin: 0 0 1.6rem;
  color: var(--color-text-secondary);
  line-height: 1.6;
}

.status-actions {
  display: flex;
  justify-content: center;
  gap: var(--spacing-sm);
  flex-wrap: wrap;
}

.action-primary,
.action-secondary {
  text-decoration: none;
  padding: 0.55rem 1.25rem;
  border-radius: var(--border-radius-md);
  font-weight: var(--font-weight-medium);
}

.action-primary {
  background: var(--color-primary);
  color: #fff;
}

.action-secondary {
  border: 1px solid var(--color-border);
  color: var(--color-text-primary);
  background: #fff;
}
</style>
