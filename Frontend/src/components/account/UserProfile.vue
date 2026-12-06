<template>
  <div class="user-profile">
    <div v-if="accountStore.isLoggedIn" class="profile-card logged-in">
      <div class="profile-avatar">
        <span class="avatar-initials">{{ userInitials }}</span>
      </div>
      <h3 class="profile-name">{{ accountStore.userInfo?.username || '用户' }}</h3>
      <p class="profile-label">已登录用户</p>

      <div class="profile-actions">
        <button type="button" class="btn btn-secondary" @click="togglePasswordPanel">
          {{ showPasswordPanel ? '收起改密' : '修改密码' }}
        </button>
        <button type="button" class="btn btn-secondary" @click="toggleSessionsPanel">
          {{ showSessionsPanel ? '收起设备' : '在线设备' }}
        </button>
        <button
          type="button"
          class="btn btn-error"
          :disabled="loggingOut"
          @click="handleLogout(false)"
        >
          {{ loggingOut ? '退出中...' : '退出登录' }}
        </button>
        <button
          type="button"
          class="btn btn-outline-danger"
          :disabled="loggingOut"
          @click="handleLogout(true)"
        >
          退出全部设备
        </button>
      </div>

      <form v-if="showPasswordPanel" class="security-panel" @submit.prevent="handleChangePassword">
        <input
          v-model="pwdForm.old_password"
          type="password"
          autocomplete="current-password"
          placeholder="当前密码"
          required
        />
        <p v-if="pwdFieldErrors.old_password?.[0]" class="field-error">
          {{ pwdFieldErrors.old_password[0] }}
        </p>
        <input
          v-model="pwdForm.new_password1"
          type="password"
          autocomplete="new-password"
          placeholder="新密码（至少8位）"
          required
        />
        <p v-if="pwdFieldErrors.new_password1?.[0]" class="field-error">
          {{ pwdFieldErrors.new_password1[0] }}
        </p>
        <input
          v-model="pwdForm.new_password2"
          type="password"
          autocomplete="new-password"
          placeholder="确认新密码"
          required
        />
        <p v-if="pwdFieldErrors.new_password2?.[0]" class="field-error">
          {{ pwdFieldErrors.new_password2[0] }}
        </p>
        <button type="submit" class="btn btn-primary" :disabled="accountStore.isLoading">
          提交修改
        </button>
      </form>

      <div v-if="showSessionsPanel" class="security-panel">
        <p v-if="sessionsLoading" class="panel-hint">加载中...</p>
        <p v-else-if="sessions.length === 0" class="panel-hint">暂无活跃设备记录</p>
        <ul v-else class="session-list">
          <li v-for="item in sessions" :key="item.sid" class="session-item">
            <div class="session-meta">
              <strong>{{ item.is_current ? '当前设备' : '其他设备' }}</strong>
              <span>{{ item.ip }} · {{ item.device }}</span>
            </div>
            <button
              v-if="!item.is_current"
              type="button"
              class="btn-kick"
              :disabled="revokingSid === item.sid"
              @click="handleRevokeSession(item.sid)"
            >
              {{ revokingSid === item.sid ? '处理中...' : '下线' }}
            </button>
          </li>
        </ul>
      </div>
    </div>
    <div v-else class="profile-card not-logged-in">
      <div class="not-logged-icon">👤</div>
      <p class="not-logged-text">您尚未登录</p>
      <p class="not-logged-hint">登录后可享受更多功能</p>
      <RouterLink to="/signup_login" class="btn btn-primary">立即登录</RouterLink>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { useAccountStore } from '@/stores/account'
import { useRouter, RouterLink } from 'vue-router'
import { message } from '@/utils/message'
import type { SessionInfo } from '@/types/auth'

const accountStore = useAccountStore()
const router = useRouter()

const loggingOut = ref(false)
const showPasswordPanel = ref(false)
const showSessionsPanel = ref(false)
const sessionsLoading = ref(false)
const revokingSid = ref<string | null>(null)
const sessions = ref<SessionInfo[]>([])
const pwdFieldErrors = ref<Record<string, string[]>>({})

const pwdForm = reactive({
  old_password: '',
  new_password1: '',
  new_password2: '',
})

const userInitials = computed(() => {
  const username = accountStore.userInfo?.username || '用户'
  return username.slice(0, 2).toUpperCase()
})

const handleLogout = async (allDevices = false) => {
  if (loggingOut.value) return
  loggingOut.value = true
  try {
    await accountStore.logout({ all_devices: allDevices })
    await router.push('/signup_login')
  } finally {
    loggingOut.value = false
  }
}

const togglePasswordPanel = () => {
  showPasswordPanel.value = !showPasswordPanel.value
}

const handleChangePassword = async () => {
  pwdFieldErrors.value = {}
  if (pwdForm.new_password1 !== pwdForm.new_password2) {
    pwdFieldErrors.value = { new_password2: ['两次输入的新密码不一致'] }
    message.error('两次输入的新密码不一致')
    return
  }
  const res = await accountStore.changePassword({ ...pwdForm })
  if (res.success) {
    message.success('密码修改成功，其他设备已下线')
    pwdForm.old_password = ''
    pwdForm.new_password1 = ''
    pwdForm.new_password2 = ''
    showPasswordPanel.value = false
  } else {
    pwdFieldErrors.value = res.fieldErrors ?? {}
    message.error(res.error || '修改密码失败')
  }
}

const loadSessions = async () => {
  sessionsLoading.value = true
  try {
    const res = await accountStore.listSessions()
    if (res.success && res.data) {
      sessions.value = res.data
    } else if (!res.cancelled && res.error) {
      message.error(res.error)
    }
  } finally {
    sessionsLoading.value = false
  }
}

const toggleSessionsPanel = async () => {
  showSessionsPanel.value = !showSessionsPanel.value
  if (showSessionsPanel.value) {
    await loadSessions()
  }
}

const handleRevokeSession = async (sid: string) => {
  if (revokingSid.value === sid) return
  revokingSid.value = sid
  try {
    const res = await accountStore.revokeSession(sid)
    if (res.success) {
      message.success('已下线该设备')
      sessions.value = sessions.value.filter(item => item.sid !== sid)
    } else if (!res.cancelled) {
      message.error(res.error || '下线失败')
    }
  } finally {
    if (revokingSid.value === sid) {
      revokingSid.value = null
    }
  }
}
</script>

<style scoped>
.user-profile {
  width: 100%;
}

.field-error {
  margin: -0.25rem 0 0.25rem;
  color: var(--color-error);
  font-size: 0.82rem;
  text-align: left;
}

.profile-card {
  background-color: var(--color-bg-secondary);
  border: 1px solid var(--color-border);
  border-radius: var(--border-radius-lg);
  padding: var(--spacing-xl);
  text-align: center;
  transition: all var(--transition-normal);
}

.profile-card:hover {
  box-shadow: var(--shadow-md);
  border-color: var(--color-primary);
}

/* Logged In State */
.logged-in {
  background: linear-gradient(135deg, rgba(0, 102, 204, 0.05) 0%, rgba(0, 102, 204, 0.02) 100%);
}

.profile-avatar {
  display: inline-flex;
  width: 80px;
  height: 80px;
  align-items: center;
  justify-content: center;
  background-color: var(--color-primary);
  color: white;
  border-radius: 50%;
  margin-bottom: var(--spacing-lg);
  font-size: 2rem;
  font-weight: var(--font-weight-bold);
  box-shadow: var(--shadow-md);
}

.avatar-initials {
  display: flex;
  align-items: center;
  justify-content: center;
}

.profile-name {
  font-size: 1.5rem;
  margin: 0 0 var(--spacing-xs) 0;
  color: var(--color-text-primary);
  font-weight: var(--font-weight-bold);
}

.profile-label {
  color: var(--color-text-secondary);
  font-size: 0.95rem;
  margin: 0 0 var(--spacing-lg) 0;
}

/* Not Logged In State */
.not-logged-in {
  background: linear-gradient(135deg, rgba(250, 173, 20, 0.05) 0%, rgba(250, 173, 20, 0.02) 100%);
}

.not-logged-icon {
  font-size: 3rem;
  margin-bottom: var(--spacing-lg);
  display: block;
  opacity: 0.8;
}

.not-logged-text {
  font-size: 1.2rem;
  margin: 0 0 var(--spacing-xs) 0;
  color: var(--color-text-primary);
  font-weight: var(--font-weight-medium);
}

.not-logged-hint {
  color: var(--color-text-secondary);
  margin: 0 0 var(--spacing-lg) 0;
  font-size: 0.95rem;
}

/* Buttons */
.btn {
  padding: var(--spacing-sm) var(--spacing-lg);
  border-radius: var(--border-radius-md);
  border: none;
  font-weight: var(--font-weight-medium);
  cursor: pointer;
  transition: all var(--transition-fast);
  font-size: 1rem;
  text-decoration: none;
  display: inline-block;
}

.btn-primary {
  background-color: var(--color-primary);
  color: white;
  box-shadow: var(--shadow-sm);
}

.btn-primary:hover {
  background-color: var(--color-primary-hover);
  box-shadow: var(--shadow-md);
  transform: translateY(-2px);
}

.btn-error {
  background-color: var(--color-error);
  color: white;
  box-shadow: var(--shadow-sm);
}

.btn-error:hover {
  background-color: #e64845;
  box-shadow: var(--shadow-md);
  transform: translateY(-2px);
}

.profile-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: var(--spacing-sm);
}

.btn-secondary {
  background-color: var(--color-bg-primary);
  color: var(--color-text-primary);
  border: 1px solid var(--color-border);
}

.btn-outline-danger {
  background-color: transparent;
  color: var(--color-error);
  border: 1px solid var(--color-error);
}

.security-panel {
  margin-top: var(--spacing-md);
  padding: var(--spacing-md);
  border: 1px solid var(--color-border);
  border-radius: var(--border-radius-md);
  display: flex;
  flex-direction: column;
  gap: var(--spacing-sm);
  text-align: left;
}

.security-panel input {
  width: 100%;
  padding: var(--spacing-xs) var(--spacing-sm);
  border: 1px solid var(--color-border);
  border-radius: var(--border-radius-sm);
  box-sizing: border-box;
}

.panel-hint {
  margin: 0;
  font-size: 0.9rem;
  color: var(--color-text-secondary);
}

.session-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: var(--spacing-xs);
}

.session-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--spacing-sm);
  padding: var(--spacing-xs) 0;
  border-bottom: 1px solid var(--color-border);
}

.session-meta {
  display: flex;
  flex-direction: column;
  font-size: 0.85rem;
  color: var(--color-text-secondary);
}

.btn-kick {
  padding: 0.25rem 0.6rem;
  border: 1px solid var(--color-error);
  border-radius: var(--border-radius-sm);
  background: transparent;
  color: var(--color-error);
  cursor: pointer;
}

/* Responsive */
@media (max-width: 768px) {
  .profile-card {
    padding: var(--spacing-lg);
  }

  .profile-avatar {
    width: 64px;
    height: 64px;
    font-size: 1.5rem;
  }

  .profile-name {
    font-size: 1.3rem;
  }
}
</style>
