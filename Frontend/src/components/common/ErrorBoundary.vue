<template>
  <slot v-if="!hasError" :key="retryKey" />
  <section v-else class="error-boundary" role="alert">
    <div class="error-boundary-card">
      <p class="error-boundary-code">页面渲染异常</p>
      <h2>当前页面出现意外错误</h2>
      <p class="error-boundary-detail">{{ errorMessage }}</p>
      <div class="error-boundary-actions">
        <button type="button" class="btn-retry" @click="handleRetry">重新加载当前视图</button>
        <button type="button" class="btn-home" @click="handleGoHome">返回首页</button>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onErrorCaptured, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { reportFrontendError } from '@/utils/error-monitor'

const route = useRoute()
const router = useRouter()

const hasError = ref(false)
const errorMessage = ref('')
const retryKey = ref(0)

onErrorCaptured((err, _instance, info) => {
  hasError.value = true
  errorMessage.value = err instanceof Error && err.message ? err.message : '组件渲染失败，请重试'
  reportFrontendError(err, 'vue', `ErrorBoundary:${info}`)
  return false
})

watch(
  () => route.fullPath,
  () => {
    if (hasError.value) {
      hasError.value = false
      errorMessage.value = ''
    }
  }
)

const handleRetry = () => {
  hasError.value = false
  errorMessage.value = ''
  retryKey.value += 1
}

const handleGoHome = async () => {
  hasError.value = false
  errorMessage.value = ''
  await router.replace('/')
}
</script>

<style scoped>
.error-boundary {
  min-height: 60vh;
  display: grid;
  place-items: center;
  padding: var(--spacing-xl) var(--spacing-lg);
}

.error-boundary-card {
  width: min(520px, 100%);
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border);
  border-radius: var(--border-radius-lg);
  padding: var(--spacing-xl);
  box-shadow: var(--shadow-md);
  text-align: center;
}

.error-boundary-code {
  margin: 0;
  font-size: 0.85rem;
  font-weight: var(--font-weight-bold);
  color: var(--color-error);
}

.error-boundary-card h2 {
  margin: 0.5rem 0 0;
  color: var(--color-text-primary);
}

.error-boundary-detail {
  margin: 0.75rem 0 var(--spacing-lg);
  color: var(--color-text-secondary);
  font-size: 0.92rem;
  word-break: break-word;
}

.error-boundary-actions {
  display: flex;
  justify-content: center;
  gap: var(--spacing-sm);
  flex-wrap: wrap;
}

.btn-retry,
.btn-home {
  padding: 0.55rem 1.1rem;
  border-radius: var(--border-radius-md);
  font-size: 0.92rem;
  font-weight: var(--font-weight-medium);
  cursor: pointer;
}

.btn-retry {
  border: none;
  background: var(--color-primary);
  color: #fff;
}

.btn-home {
  border: 1px solid var(--color-border);
  background: var(--color-bg-secondary);
  color: var(--color-text-primary);
}
</style>
