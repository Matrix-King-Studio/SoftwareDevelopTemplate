<template>
  <div class="login-form">
    <template v-if="!showResetPanel">
      <h3>登录账户</h3>
      <form method="post" @submit.prevent="handleSubmit">
        <div class="form-group">
          <label for="username">用户名</label>
          <input
            id="username"
            v-model="formData.username"
            name="username"
            type="text"
            autocomplete="username"
            autocapitalize="none"
            autocorrect="off"
            spellcheck="false"
            placeholder="请输入用户名"
            required
          />
          <p v-if="fieldErrors.username?.[0]" class="field-error">{{ fieldErrors.username[0] }}</p>
        </div>

        <div class="form-group">
          <label for="password">密码</label>
          <input
            id="password"
            v-model="formData.password"
            name="password"
            type="password"
            autocomplete="current-password"
            placeholder="请输入密码"
            required
          />
          <p v-if="fieldErrors.password?.[0]" class="field-error">{{ fieldErrors.password[0] }}</p>
        </div>

        <div class="form-actions">
          <button type="submit" :disabled="loading" class="submit-btn">
            <span v-if="!loading">登录</span>
            <span v-else>
              <span class="spinner"></span>
              登录中...
            </span>
          </button>
        </div>

        <div v-if="loginNotice" class="success-message" role="status">
          {{ loginNotice }}
        </div>

        <div v-if="errorMessage" class="error-message" role="alert">
          <span class="error-icon">!</span>
          {{ errorMessage }}
        </div>

        <div class="form-footer">
          <button type="button" class="forgot-password" @click="openResetPanel">忘记密码？</button>
        </div>
      </form>
    </template>

    <template v-else>
      <h3>重置密码</h3>
      <form method="post" @submit.prevent="handleResetRequest">
        <div class="form-group">
          <label for="reset-username">用户名</label>
          <input
            id="reset-username"
            v-model="resetForm.username"
            type="text"
            placeholder="请输入用户名"
            required
          />
        </div>
        <div class="form-group">
          <label for="reset-email">账号绑定邮箱</label>
          <input
            id="reset-email"
            v-model="resetForm.email"
            type="email"
            placeholder="请输入绑定的邮箱地址"
            required
          />
        </div>
        <div class="form-actions">
          <button type="submit" :disabled="loading" class="submit-btn">发送一次性重置令牌</button>
        </div>
      </form>

      <form method="post" @submit.prevent="handleResetConfirm">
        <div class="form-group">
          <label for="reset-token">重置令牌</label>
          <input
            id="reset-token"
            v-model="resetForm.resetToken"
            type="text"
            placeholder="请输入邮件收到的重置令牌"
            required
          />
        </div>
        <div class="form-group">
          <label for="reset-new-password1">新密码</label>
          <input
            id="reset-new-password1"
            v-model="resetForm.newPassword1"
            type="password"
            autocomplete="new-password"
            placeholder="请输入新密码（至少8位）"
            minlength="8"
            required
          />
          <p v-if="fieldErrors.new_password1?.[0]" class="field-error">
            {{ fieldErrors.new_password1[0] }}
          </p>
        </div>
        <div class="form-group">
          <label for="reset-new-password2">确认新密码</label>
          <input
            id="reset-new-password2"
            v-model="resetForm.newPassword2"
            type="password"
            autocomplete="new-password"
            placeholder="请再次输入新密码"
            minlength="8"
            required
          />
          <p v-if="fieldErrors.new_password2?.[0]" class="field-error">
            {{ fieldErrors.new_password2[0] }}
          </p>
        </div>
        <div class="form-actions">
          <button type="submit" :disabled="loading" class="submit-btn">确认重置密码</button>
        </div>
      </form>

      <div v-if="resetFeedback" class="success-message" role="status">
        {{ resetFeedback }}
      </div>
      <div v-if="errorMessage" class="error-message" role="alert">
        <span class="error-icon">!</span>
        {{ errorMessage }}
      </div>

      <div class="form-footer">
        <button type="button" class="forgot-password" @click="closeResetPanel">返回登录</button>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { reactive, ref, computed } from 'vue'
import { useAccountStore } from '@/stores/account'
import { useRoute, useRouter } from 'vue-router'
import { sanitizeRedirect } from '@/router/guards'
import { message } from '@/utils/message'

const emit = defineEmits<{
  'login-success': []
}>()

const accountStore = useAccountStore()
const route = useRoute()
const router = useRouter()

const formData = reactive({
  username: '',
  password: '',
})

const showResetPanel = ref(false)
const loginNotice = ref('')
const resetFeedback = ref('')
const resetForm = reactive({
  username: '',
  email: '',
  resetToken: '',
  newPassword1: '',
  newPassword2: '',
})

const loading = computed(() => accountStore.isLoading)
const errorMessage = ref('')
const fieldErrors = ref<Record<string, string[]>>({})

const openResetPanel = () => {
  errorMessage.value = ''
  loginNotice.value = ''
  resetFeedback.value = ''
  fieldErrors.value = {}
  resetForm.username = formData.username
  showResetPanel.value = true
}

const closeResetPanel = () => {
  errorMessage.value = ''
  resetFeedback.value = ''
  fieldErrors.value = {}
  showResetPanel.value = false
}

const handleSubmit = async () => {
  if (loading.value) return
  if (!formData.username || !formData.password) {
    errorMessage.value = '请填写完整的登录信息'
    return
  }

  errorMessage.value = ''
  loginNotice.value = ''
  fieldErrors.value = {}

  const result = await accountStore.login(formData.username, formData.password)

  if (result.success) {
    emit('login-success')
    const safeRedirect = sanitizeRedirect(route.query.redirect)
    await router.replace(safeRedirect)
  } else {
    console.error('登录失败:', result.error)
    errorMessage.value = result.error || '登录失败，请检查用户名和密码'
    fieldErrors.value = result.fieldErrors ?? {}
  }
}

const handleResetRequest = async () => {
  if (loading.value) return
  errorMessage.value = ''
  resetFeedback.value = ''
  fieldErrors.value = {}
  const result = await accountStore.requestPasswordReset({
    username: resetForm.username.trim(),
    email: resetForm.email.trim(),
  })
  if (result.success) {
    resetFeedback.value = result.message || '如果账号与绑定邮箱匹配，重置说明已发送'
  } else {
    errorMessage.value = result.error || '申请重置失败'
    fieldErrors.value = result.fieldErrors ?? {}
  }
}

const handleResetConfirm = async () => {
  if (loading.value) return
  errorMessage.value = ''
  resetFeedback.value = ''
  fieldErrors.value = {}
  if (!resetForm.username.trim()) {
    errorMessage.value = '请先填写需要重置密码的用户名'
    return
  }
  if (resetForm.newPassword1.length < 8) {
    errorMessage.value = '新密码长度至少为 8 位'
    return
  }
  if (resetForm.newPassword1 !== resetForm.newPassword2) {
    errorMessage.value = '两次输入的新密码不一致'
    return
  }
  const result = await accountStore.confirmPasswordReset({
    username: resetForm.username.trim(),
    reset_token: resetForm.resetToken.trim(),
    new_password1: resetForm.newPassword1,
    new_password2: resetForm.newPassword2,
  })
  if (result.success) {
    formData.username = resetForm.username.trim()
    formData.password = ''
    resetForm.resetToken = ''
    resetForm.newPassword1 = ''
    resetForm.newPassword2 = ''
    showResetPanel.value = false
    resetFeedback.value = ''
    loginNotice.value = result.message || '密码重置成功，请使用新密码登录'
    message.success(loginNotice.value)
  } else {
    errorMessage.value = result.error || '密码重置失败'
    fieldErrors.value = result.fieldErrors ?? {}
  }
}
</script>

<style scoped>
.login-form {
  width: 100%;
}

.login-form h3 {
  margin: 0 0 var(--spacing-lg) 0;
  text-align: center;
  color: var(--color-text-primary);
  font-size: 1.5rem;
  font-weight: var(--font-weight-bold);
}

.form-group {
  margin-bottom: var(--spacing-md);
}

.field-error {
  margin: 0.3rem 0 0;
  color: var(--color-error);
  font-size: 0.84rem;
}

.form-group label {
  display: block;
  margin-bottom: var(--spacing-xs);
  color: var(--color-text-primary);
  font-weight: var(--font-weight-medium);
  font-size: 0.95rem;
}

.form-group input {
  width: 100%;
  padding: var(--spacing-sm) var(--spacing-md);
  border: 1px solid var(--color-border);
  border-radius: var(--border-radius-md);
  font-size: 1rem;
  box-sizing: border-box;
  background-color: var(--color-bg-secondary);
  color: var(--color-text-primary);
  transition: all var(--transition-fast);
}

.form-group input::placeholder {
  color: var(--color-text-secondary);
}

.form-group input:focus {
  outline: none;
  border-color: var(--color-primary);
  box-shadow: 0 0 0 3px var(--color-primary-light);
}

.form-actions {
  margin: var(--spacing-lg) 0;
}

.submit-btn {
  width: 100%;
  padding: var(--spacing-sm) var(--spacing-md);
  background-color: var(--color-primary);
  color: white;
  border: none;
  border-radius: var(--border-radius-md);
  font-size: 1rem;
  font-weight: var(--font-weight-medium);
  cursor: pointer;
  transition: all var(--transition-fast);
  display: flex;
  align-items: center;
  justify-content: center;
  gap: var(--spacing-xs);
}

.submit-btn:hover:not(:disabled) {
  background-color: var(--color-primary-hover);
  box-shadow: var(--shadow-md);
  transform: translateY(-1px);
}

.submit-btn:disabled {
  background-color: var(--color-border-dark);
  cursor: not-allowed;
  opacity: 0.7;
}

.submit-btn:active:not(:disabled) {
  transform: translateY(0);
}

.spinner {
  display: inline-block;
  width: 12px;
  height: 12px;
  border: 2px solid rgba(255, 255, 255, 0.3);
  border-top-color: white;
  border-radius: 50%;
  animation: spin 0.6s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

.error-message {
  background-color: #fff1f0;
  color: var(--color-error);
  padding: var(--spacing-sm) var(--spacing-md);
  border-radius: var(--border-radius-md);
  margin-top: var(--spacing-md);
  display: flex;
  align-items: center;
  gap: var(--spacing-xs);
  font-size: 0.95rem;
  border: 1px solid #ffccc7;
}

.error-icon {
  display: inline-flex;
  width: 20px;
  height: 20px;
  align-items: center;
  justify-content: center;
  background-color: var(--color-error);
  color: white;
  border-radius: 50%;
  font-weight: var(--font-weight-bold);
  font-size: 0.8rem;
}

.form-footer {
  text-align: right;
  margin-top: var(--spacing-md);
}

.forgot-password {
  background: transparent;
  border: none;
  padding: 0;
  cursor: pointer;
  color: var(--color-primary);
  text-decoration: none;
  font-size: 0.95rem;
  transition: color var(--transition-fast);
}

.success-message {
  background-color: #f6ffed;
  color: var(--color-success);
  padding: var(--spacing-sm) var(--spacing-md);
  border-radius: var(--border-radius-md);
  margin-top: var(--spacing-md);
  font-size: 0.95rem;
  border: 1px solid #b7eb8f;
}

.forgot-password:hover {
  color: var(--color-primary-hover);
  text-decoration: underline;
}
</style>
