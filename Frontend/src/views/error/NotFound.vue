<template>
  <section class="status-page" role="alert">
    <div class="status-card">
      <p class="status-code">404</p>
      <h1>页面不存在</h1>
      <p class="status-desc">你访问的地址可能已移动或输入有误，请返回首页继续浏览。</p>
      <div class="status-actions">
        <RouterLink to="/" class="action-primary">返回首页</RouterLink>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { RouterLink } from 'vue-router'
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
  color: var(--color-primary);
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
}

.action-primary {
  text-decoration: none;
  padding: 0.55rem 1.25rem;
  border-radius: var(--border-radius-md);
  font-weight: var(--font-weight-medium);
  background: var(--color-primary);
  color: #fff;
}
</style>
