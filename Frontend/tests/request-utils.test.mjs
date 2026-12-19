import assert from 'node:assert/strict'
import { Buffer } from 'node:buffer'
import { existsSync } from 'node:fs'
import { registerHooks } from 'node:module'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { dirname, join, resolve } from 'node:path'
import test from 'node:test'

const srcRoot = resolve(dirname(fileURLToPath(import.meta.url)), '../src')

// 为 Node 原生测试注册 '@/...' 路径别名、省略 .ts 扩展名以及 .vue 单文件组件桩
registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier.startsWith('@/')) {
      const base = join(srcRoot, specifier.slice(2))
      for (const candidate of [`${base}.ts`, join(base, 'index.ts'), `${base}.js`]) {
        if (existsSync(candidate)) {
          return { url: pathToFileURL(candidate).href, shortCircuit: true }
        }
      }
    }
    if (specifier.startsWith('.') && context.parentURL?.startsWith('file:')) {
      const parentDir = dirname(fileURLToPath(context.parentURL))
      const base = resolve(parentDir, specifier)
      for (const candidate of [`${base}.ts`, join(base, 'index.ts')]) {
        if (existsSync(candidate)) {
          return { url: pathToFileURL(candidate).href, shortCircuit: true }
        }
      }
    }
    return nextResolve(specifier, context)
  },
  load(url, context, nextLoad) {
    if (url.endsWith('.vue')) {
      return {
        format: 'module',
        source: 'export default {}',
        shortCircuit: true,
      }
    }
    if (url.endsWith('/src/router/index.ts')) {
      return {
        format: 'module',
        source:
          "export default { currentRoute: { value: { path: '/', fullPath: '/' } }, replace: async () => {} }",
        shortCircuit: true,
      }
    }
    return nextLoad(url, context)
  },
})

// 模拟浏览器 localStorage，供 token / request-client 测试使用
const memoryStorage = new Map()
globalThis.localStorage = {
  getItem: key => (memoryStorage.has(key) ? memoryStorage.get(key) : null),
  setItem: (key, value) => memoryStorage.set(key, String(value)),
  removeItem: key => memoryStorage.delete(key),
  clear: () => memoryStorage.clear(),
}

const { generateRequestKey, isBinaryPayload } = await import('../src/api/core/request-helpers.ts')
const { cancelManager } = await import('../src/api/core/request-cancel.ts')
const { cacheManager } = await import('../src/api/core/request-cache.ts')
const { initializeRuntimeConfig } = await import('../src/config/runtime.ts')
await initializeRuntimeConfig({ development: true, apiBaseUrl: '/api' })

const { buildAuthCacheNamespace, decodeBase64Url, parseTokenPayload } =
  await import('../src/api/core/request-client.ts')
const { ApiError, ErrorType } = await import('../src/types/error.ts')

const encodeJwtSegment = obj => Buffer.from(JSON.stringify(obj), 'utf8').toString('base64url')

test('generateRequestKey normalizes object key order and includes both params and data', () => {
  const keyA = generateRequestKey('/items/', 'post', { b: 2, a: 1 }, { y: 1, x: 2 })
  const keyB = generateRequestKey('/items/', 'POST', { a: 1, b: 2 }, { x: 2, y: 1 })
  const keyC = generateRequestKey('/items/', 'POST', { a: 1, b: 2 }, { x: 9, y: 1 })
  assert.equal(keyA, keyB)
  assert.notEqual(keyA, keyC)
})

test('isBinaryPayload identifies FormData and binary buffers', () => {
  assert.equal(isBinaryPayload(new FormData()), true)
  assert.equal(isBinaryPayload(new Uint8Array([1, 2, 3])), true)
  assert.equal(isBinaryPayload({ name: 'plain' }), false)
})

test('CancelManager reject-new does not delete the active request when duplicate completes', () => {
  cancelManager.cancelAllRequests()
  const first = cancelManager.addPendingRequest('/orders/', 'POST', undefined, 'reject-new', {
    id: 1,
  })
  assert.equal(first.registered, true)
  assert.equal(first.controller.signal.aborted, false)

  const duplicate = cancelManager.addPendingRequest('/orders/', 'POST', undefined, 'reject-new', {
    id: 1,
  })
  assert.equal(duplicate.registered, false)
  assert.equal(duplicate.controller.signal.aborted, true)

  // 即使按 duplicate 的 controller 触发清理，活跃的 first 依然保留，第三次点击仍被拦截
  cancelManager.clearByKey(duplicate.requestKey, duplicate.controller)
  assert.equal(cancelManager.isPending('/orders/', 'POST', undefined, { id: 1 }), true)

  const third = cancelManager.addPendingRequest('/orders/', 'POST', undefined, 'reject-new', {
    id: 1,
  })
  assert.equal(third.registered, false)
  assert.equal(third.controller.signal.aborted, true)

  // 只有 first 自身清理才会移除登记
  cancelManager.clearByKey(first.requestKey, first.controller)
  assert.equal(cancelManager.isPending('/orders/', 'POST', undefined, { id: 1 }), false)
})

test('CancelManager cancel-old does not delete the newer request when old request aborts', () => {
  cancelManager.cancelAllRequests()
  const oldReq = cancelManager.addPendingRequest('/search/', 'GET', { q: 'a' }, 'cancel-old')
  const newReq = cancelManager.addPendingRequest('/search/', 'GET', { q: 'a' }, 'cancel-old')

  assert.equal(oldReq.controller.signal.aborted, true)
  assert.equal(newReq.controller.signal.aborted, false)

  // 旧请求 abort 后进入错误处理清理，不能误删新请求
  cancelManager.clearByKey(oldReq.requestKey, oldReq.controller)
  assert.equal(cancelManager.isPending('/search/', 'GET', { q: 'a' }), true)

  cancelManager.clearByKey(newReq.requestKey, newReq.controller)
  assert.equal(cancelManager.isPending('/search/', 'GET', { q: 'a' }), false)
})

test('JWT UTF-8 Base64Url decoding and auth cache namespace align with backend payload', () => {
  const payload = {
    token_type: 'access',
    user_id: 42,
    token_version: 3,
    username: '中文用户',
  }
  const token1 = `${encodeJwtSegment({ alg: 'HS256' })}.${encodeJwtSegment(payload)}.sig1`
  const token2 = `${encodeJwtSegment({ alg: 'HS256' })}.${encodeJwtSegment({ ...payload, jti: 'other' })}.sig2`

  assert.deepEqual(JSON.parse(decodeBase64Url(encodeJwtSegment(payload))), payload)
  assert.equal(parseTokenPayload(token1)?.username, '中文用户')
  assert.equal(buildAuthCacheNamespace(token1), 'auth:default:42:3')
  // 静默刷新 access_token（jti/exp 变化但 token_version 不变）后，缓存命名空间保持一致
  assert.equal(buildAuthCacheNamespace(token1), buildAuthCacheNamespace(token2))
})

test('CacheManager enforces upper bound to prevent unbounded memory growth', () => {
  cacheManager.clear()
  for (let idx = 0; idx < 250; idx += 1) {
    cacheManager.set(`k-${idx}`, idx, 60_000)
  }
  assert.ok(cacheManager.size() <= 200)
  assert.equal(cacheManager.has('k-0'), false)
  assert.equal(cacheManager.get('k-249'), 249)
  cacheManager.clear()
})

test('ApiError carries requestId, errorCode, fieldErrors and identifies timeout errors', () => {
  const err = new ApiError(
    ErrorType.TIMEOUT_ERROR,
    '请求超时',
    400,
    400,
    undefined,
    undefined,
    'rid-999',
    {
      code: 'AUTH_USERNAME_TAKEN',
      detail: 'username: 该用户名已被注册',
      fieldErrors: { username: ['该用户名已被注册'] },
    }
  )
  assert.equal(err.isTimeoutError(), true)
  assert.equal(err.requestId, 'rid-999')
  assert.equal(err.hasErrorCode('AUTH_USERNAME_TAKEN'), true)
  assert.equal(err.getFieldError('username'), '该用户名已被注册')
})

test('both response paths parse the error object and keep business data separate', async () => {
  const { handleError } = await import('../src/api/core/error-handler.ts')
  const { handleResponse } = await import('../src/api/core/response-handler.ts')
  const response = {
    config: {},
    status: 400,
    headers: { 'x-request-id': 'rid-validation' },
    data: {
      code: 400,
      message: '请确认填写内容',
      data: { row: 3 },
      error: {
        code: 'AUTH_USERNAME_TAKEN',
        detail: 'username: 该用户名已被注册',
        fieldErrors: { username: ['该用户名已被注册'] },
      },
    },
  }
  const matchesPayload = error => {
    assert.ok(error instanceof ApiError)
    assert.equal(error.message, '请确认填写内容')
    assert.equal(error.errorCode, 'AUTH_USERNAME_TAKEN')
    assert.equal(error.error?.detail, 'username: 该用户名已被注册')
    assert.equal(error.getFieldError('username'), '该用户名已被注册')
    assert.equal(error.requestId, 'rid-validation')
    assert.deepEqual(error.data, { row: 3 })
    return true
  }

  await assert.rejects(() => handleError({ response }, {}, false), matchesPayload)
  assert.throws(() => handleResponse({ ...response, status: 200 }), matchesPayload)
})

test('401 errorCode routing: only AUTH_TOKEN_EXPIRED refreshes, disabled/invalid logs out directly', async () => {
  const { handleError } = await import('../src/api/core/error-handler.ts')
  const { tokenRefreshManager } = await import('../src/auth/token-refresh.ts')
  const { ERROR_CODE } = await import('../src/config/api.ts')

  const originalHandleRefresh = tokenRefreshManager.handleRefresh
  const originalRedirect = tokenRefreshManager.redirectToLogin
  let refreshCount = 0
  let redirectCount = 0

  tokenRefreshManager.handleRefresh = async () => {
    refreshCount += 1
    return 'fresh-token'
  }
  tokenRefreshManager.redirectToLogin = () => {
    redirectCount += 1
  }

  try {
    const fakeAxios = { request: async () => ({ code: 200, data: { ok: true } }) }
    const handleUnauthorized = data => {
      const config = { url: '/auth/user/', method: 'get' }
      const response = { status: 401, data: { code: 401, ...data } }
      return handleError({ config, response }, fakeAxios, true)
    }

    // 1. AUTH_USER_DISABLED：直接清空登录态跳转，不浪费刷新请求
    await assert.rejects(
      () =>
        handleUnauthorized({
          error: { code: ERROR_CODE.AUTH_USER_DISABLED, detail: '账号已停用' },
          message: '账号已停用',
        }),
      err => err instanceof ApiError && err.hasErrorCode(ERROR_CODE.AUTH_USER_DISABLED)
    )
    assert.equal(refreshCount, 0)
    assert.equal(redirectCount, 1)

    // 2. AUTH_REQUIRED：未登录访问，不调用刷新
    await assert.rejects(
      () =>
        handleUnauthorized({
          errorCode: ERROR_CODE.AUTH_REQUIRED,
          message: '身份认证信息未提供。',
        }),
      err => err instanceof ApiError && err.hasErrorCode(ERROR_CODE.AUTH_REQUIRED)
    )
    assert.equal(refreshCount, 0)
    assert.equal(redirectCount, 1)

    // 3. AUTH_TOKEN_EXPIRED：静默刷新并重放请求成功
    const result = await handleUnauthorized({
      error: { code: ERROR_CODE.AUTH_TOKEN_EXPIRED, detail: '访问令牌已过期' },
      message: 'access_token 已过期',
    })
    assert.equal(refreshCount, 1)
    assert.deepEqual(result, { code: 200, data: { ok: true } })
  } finally {
    tokenRefreshManager.handleRefresh = originalHandleRefresh
    tokenRefreshManager.redirectToLogin = originalRedirect
  }
})

test('401 retry failure does not redirect to login when token refresh succeeded', async () => {
  const { handleResolvedApiError } = await import('../src/api/core/error-handler.ts')
  const { tokenRefreshManager } = await import('../src/auth/token-refresh.ts')

  const originalHandleRefresh = tokenRefreshManager.handleRefresh
  const originalRedirect = tokenRefreshManager.redirectToLogin
  let redirected = false
  tokenRefreshManager.handleRefresh = async () => 'fresh-access-token'
  tokenRefreshManager.redirectToLogin = () => {
    redirected = true
  }

  try {
    const businessFailure = new ApiError(
      ErrorType.HTTP_ERROR,
      '参数不合法',
      400,
      400,
      undefined,
      undefined,
      'rid-400'
    )
    const fakeAxios = {
      request: async () => {
        throw businessFailure
      },
    }

    await assert.rejects(
      () =>
        handleResolvedApiError({
          config: { url: '/items/', method: 'post' },
          axiosInstance: fakeAxios,
          enableTokenRefresh: true,
          status: 401,
          code: 401,
          message: 'access_token 已过期',
          errorType: ErrorType.HTTP_ERROR,
        }),
      error => {
        assert.equal(error, businessFailure)
        assert.equal(error.status, 400)
        assert.equal(error.requestId, 'rid-400')
        return true
      }
    )
    assert.equal(redirected, false)
  } finally {
    tokenRefreshManager.handleRefresh = originalHandleRefresh
    tokenRefreshManager.redirectToLogin = originalRedirect
  }
})

test('CancelManager.cancelRouteRequests preserves global requests', () => {
  cancelManager.cancelAllRequests()
  const pageReq = cancelManager.addPendingRequest(
    '/feed/',
    'GET',
    undefined,
    'cancel-old',
    undefined,
    true
  )
  const globalReq = cancelManager.addPendingRequest(
    '/auth/user/',
    'GET',
    undefined,
    'cancel-old',
    undefined,
    false
  )

  cancelManager.cancelRouteRequests('route-switch')
  assert.equal(pageReq.controller.signal.aborted, true)
  assert.equal(globalReq.controller.signal.aborted, false)
  assert.equal(cancelManager.isPending('/feed/', 'GET'), false)
  assert.equal(cancelManager.isPending('/auth/user/', 'GET'), true)
  cancelManager.cancelAllRequests()
})

test('CacheManager clones objects to prevent mutation and enforces LRU eviction', () => {
  cacheManager.clear()
  cacheManager.set('profile', { user: { name: 'alice' } }, 60_000)
  const firstRead = cacheManager.get('profile')
  firstRead.user.name = 'mutated'
  assert.equal(cacheManager.get('profile').user.name, 'alice')

  // 写入 200 条并访问 k-0 使其刷新到 LRU 尾部，写入第 201 条时应淘汰 k-1 而保留 k-0
  cacheManager.clear()
  for (let idx = 0; idx < 200; idx += 1) {
    cacheManager.set(`k-${idx}`, idx, 60_000)
  }
  assert.equal(cacheManager.get('k-0'), 0)
  cacheManager.set('k-200', 200, 60_000)
  assert.equal(cacheManager.has('k-0'), true)
  assert.equal(cacheManager.has('k-1'), false)
  cacheManager.clear()
})

test('evaluateRouteAccess enforces requiresAuth, guestOnly, safe redirect and roles', async () => {
  const { evaluateRouteAccess } = await import('../src/router/guards.ts')

  assert.deepEqual(
    evaluateRouteAccess(
      { path: '/dashboard', fullPath: '/dashboard?tab=1', meta: { requiresAuth: true } },
      { isAuthenticated: false }
    ),
    { path: '/signup_login', query: { redirect: '/dashboard?tab=1' } }
  )

  // guestOnly 已登录回跳站内地址；拒绝协议相对开放重定向
  assert.equal(
    evaluateRouteAccess(
      {
        path: '/signup_login',
        fullPath: '/signup_login?redirect=/profile',
        meta: { guestOnly: true },
        query: { redirect: '/profile' },
      },
      { isAuthenticated: true }
    ),
    '/profile'
  )
  assert.equal(
    evaluateRouteAccess(
      {
        path: '/signup_login',
        fullPath: '/signup_login?redirect=//evil.example',
        meta: { guestOnly: true },
        query: { redirect: '//evil.example' },
      },
      { isAuthenticated: true }
    ),
    '/'
  )

  // 角色校验
  assert.equal(
    evaluateRouteAccess(
      { path: '/admin-panel', fullPath: '/admin-panel', meta: { roles: ['admin'] } },
      { isAuthenticated: true, roles: ['member'] }
    ),
    '/403'
  )
  assert.equal(
    evaluateRouteAccess(
      { path: '/admin-panel', fullPath: '/admin-panel', meta: { roles: ['admin'] } },
      { isAuthenticated: true, roles: ['admin'] }
    ),
    true
  )
})

test('chunk recovery detects dynamic import failures and prevents reload loops', async () => {
  const { isChunkLoadError, tryRecoverFromChunkError } =
    await import('../src/router/chunk-recovery.ts')

  assert.equal(
    isChunkLoadError(new TypeError('Failed to fetch dynamically imported module: /assets/a.js')),
    true
  )
  assert.equal(isChunkLoadError(new Error('normal business error')), false)

  const store = new Map()
  const storage = {
    getItem: k => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, v),
  }
  let reloadCount = 0
  let currentTime = 100_000
  const reload = () => {
    reloadCount += 1
  }

  assert.equal(tryRecoverFromChunkError({ storage, reload, now: () => currentTime }), true)
  assert.equal(reloadCount, 1)
  // 30 秒内再次失败不会死循环刷新
  currentTime += 5_000
  assert.equal(tryRecoverFromChunkError({ storage, reload, now: () => currentTime }), false)
  assert.equal(reloadCount, 1)
  // 超过 30 秒后允许再次尝试
  currentTime += 31_000
  assert.equal(tryRecoverFromChunkError({ storage, reload, now: () => currentTime }), true)
  assert.equal(reloadCount, 2)
})

test('error monitor attaches runtime version and requestId and ignores cancel errors', async () => {
  const { reportFrontendError, setErrorReporter } = await import('../src/utils/error-monitor.ts')
  const captured = []
  setErrorReporter(event => captured.push(event))

  try {
    const cancelled = reportFrontendError(new ApiError(ErrorType.CANCEL_ERROR, '请求已取消'))
    assert.equal(cancelled, null)
    assert.equal(captured.length, 0)

    const apiErr = new ApiError(
      ErrorType.HTTP_ERROR,
      '服务器内部错误',
      500,
      500,
      undefined,
      undefined,
      'rid-500',
      { code: 'INTERNAL_ERROR', detail: '服务器内部错误' }
    )
    reportFrontendError(apiErr, 'vue', 'render')
    assert.equal(captured.length, 1)
    assert.equal(captured[0].requestId, 'rid-500')
    assert.equal(captured[0].errorCode, 'INTERNAL_ERROR')
    assert.equal(captured[0].releaseId, 'development')
    assert.equal(captured[0].componentInfo, 'render')
  } finally {
    setErrorReporter(null)
  }
})
