import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { initializeRuntimeConfig } from '@/config/runtime'
import { ApiError, ErrorType } from '@/types/error'
import { ERROR_CODE } from '@/config/api'

beforeAll(async () => {
  await initializeRuntimeConfig({ development: true, apiBaseUrl: '/api' })
})

describe('LoginForm.vue component integration', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.restoreAllMocks()
  })

  const mountLoginForm = async (initialPath = '/signup_login') => {
    const pinia = createPinia()
    setActivePinia(pinia)

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<div>Home</div>' } },
        { path: '/profile', component: { template: '<div>Profile</div>' } },
        { path: '/signup_login', component: { template: '<div>Login</div>' } },
      ],
    })
    await router.push(initialPath)
    await router.isReady()

    const { default: LoginForm } = await import('@/components/account/LoginForm.vue')
    const wrapper = mount(LoginForm, {
      global: {
        plugins: [pinia, router],
      },
    })
    return { wrapper, router }
  }

  it('logs in, updates Pinia store and safely redirects to target route', async () => {
    const accountApi = await import('@/api/modules/account')
    const { useAccountStore } = await import('@/stores/account')

    vi.spyOn(accountApi, 'login').mockResolvedValue({
      code: 200,
      message: '登录成功',
      requestId: 'rid-login-ok',
      data: {
        access_token: 'access-123',
        refresh_token: 'refresh-456',
        expires_in: 1800,
        user: { id: 1, username: 'alice', email: 'alice@example.com', roles: ['user'] },
      },
    })

    const { wrapper, router } = await mountLoginForm('/signup_login?redirect=/profile')
    await wrapper.find('#username').setValue('alice')
    await wrapper.find('#password').setValue('StrongPass#2026')
    await wrapper.find('form').trigger('submit.prevent')
    await flushPromises()

    const store = useAccountStore()
    expect(store.isLoggedIn).toBe(true)
    expect(store.userInfo).toEqual({
      id: 1,
      username: 'alice',
      email: 'alice@example.com',
      roles: ['user'],
    })
    expect(wrapper.emitted('login-success')).toHaveLength(1)
    expect(router.currentRoute.value.fullPath).toBe('/profile')
  })

  it('blocks protocol-relative open redirect after login', async () => {
    const accountApi = await import('@/api/modules/account')
    vi.spyOn(accountApi, 'login').mockResolvedValue({
      code: 200,
      message: '登录成功',
      data: {
        access_token: 'access-123',
        refresh_token: 'refresh-456',
        expires_in: 1800,
        user: { id: 1, username: 'alice', email: '', roles: ['user'] },
      },
    })

    const { wrapper, router } = await mountLoginForm('/signup_login?redirect=/\\evil.example')
    await wrapper.find('#username').setValue('alice')
    await wrapper.find('#password').setValue('StrongPass#2026')
    await wrapper.find('form').trigger('submit.prevent')
    await flushPromises()

    expect(router.currentRoute.value.fullPath).toBe('/')
  })

  it('renders error message with requestId when server returns 500', async () => {
    const accountApi = await import('@/api/modules/account')
    vi.spyOn(accountApi, 'login').mockRejectedValue(
      new ApiError(
        ErrorType.HTTP_ERROR,
        '服务器内部错误',
        500,
        500,
        undefined,
        undefined,
        'rid-err-500',
        { code: ERROR_CODE.INTERNAL_ERROR, detail: '服务器内部错误' }
      )
    )

    const { wrapper } = await mountLoginForm()
    await wrapper.find('#username').setValue('alice')
    await wrapper.find('#password').setValue('wrong')
    await wrapper.find('form').trigger('submit.prevent')
    await flushPromises()

    expect(wrapper.find('.error-message').text()).toContain('服务器内部错误')
    expect(wrapper.find('.error-message').text()).toContain('rid-err-500')
  })

  it('awaits logout before navigating to guestOnly login route in UserProfile.vue', async () => {
    const accountApi = await import('@/api/modules/account')
    const { useAccountStore } = await import('@/stores/account')
    const { setupRouterGuards } = await import('@/router/guards')
    const { default: UserProfile } = await import('@/components/account/UserProfile.vue')

    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAccountStore()
    store.initializeAuth()

    // 预置已登录状态
    vi.spyOn(accountApi, 'login').mockResolvedValue({
      code: 200,
      message: 'ok',
      data: {
        access_token: 'access-1',
        refresh_token: 'refresh-1',
        expires_in: 1800,
        user: { id: 1, username: 'alice', email: '', roles: ['user'] },
      },
    })
    await store.login('alice', 'StrongPass#2026')
    expect(store.isLoggedIn).toBe(true)

    let resolveLogout!: () => void
    const logoutSpy = vi.spyOn(accountApi, 'logout').mockImplementation(
      () =>
        new Promise(resolve => {
          resolveLogout = () => resolve({ code: 200, message: '退出成功', data: {} })
        })
    )

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<div>Home</div>' } },
        {
          path: '/signup_login',
          meta: { guestOnly: true },
          component: { template: '<div>Login</div>' },
        },
      ],
    })
    setupRouterGuards(router, () => ({
      isAuthenticated: store.isLoggedIn,
      roles: store.userInfo?.roles ?? [],
    }))
    await router.push('/')
    await router.isReady()

    const wrapper = mount(UserProfile, { global: { plugins: [pinia, router] } })
    await wrapper.find('.btn-error').trigger('click')
    await flushPromises()
    // 登出接口返回前不应提前触发路由跳转，防止被 guestOnly 守卫踢回首页并取消 /auth/logout/
    expect(logoutSpy).toHaveBeenCalledWith({ all_devices: false })
    expect(router.currentRoute.value.path).toBe('/')

    resolveLogout()
    await flushPromises()
    expect(store.isLoggedIn).toBe(false)
    expect(router.currentRoute.value.path).toBe('/signup_login')
    store.disposeAuthSync()
  })
})
