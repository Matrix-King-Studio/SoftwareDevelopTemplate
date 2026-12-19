import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { initializeRuntimeConfig } from '@/config/runtime'
import { ERROR_CODE } from '@/config/api'
import { ApiError, ErrorType } from '@/types/error'
import { generateRequestKey, isBinaryPayload } from '@/api/core/request-helpers'
import { cancelManager } from '@/api/core/request-cancel'
import { cacheManager } from '@/api/core/request-cache'
import { evaluateRouteAccess, sanitizeRedirect } from '@/router/guards'
import { isChunkLoadError, tryRecoverFromChunkError } from '@/router/chunk-recovery'
import {
  reportFrontendError,
  resetErrorMonitorDedup,
  sanitizeUrlForMonitor,
  setErrorReporter,
} from '@/utils/error-monitor'
import type { FrontendErrorEvent } from '@/utils/error-monitor'

const encodeJwtSegment = (obj: Record<string, unknown>): string => {
  const bytes = new TextEncoder().encode(JSON.stringify(obj))
  let binary = ''
  bytes.forEach(b => {
    binary += String.fromCharCode(b)
  })
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '')
}

beforeAll(async () => {
  await initializeRuntimeConfig({ development: true, apiBaseUrl: '/api' })
})

beforeEach(() => {
  cancelManager.cancelAllRequests()
  cacheManager.clear()
  resetErrorMonitorDedup()
  localStorage.clear()
})

describe('request helpers & CancelManager', () => {
  it('normalizes object key order and includes both params and data', () => {
    const keyA = generateRequestKey('/items/', 'post', { b: 2, a: 1 }, { y: 1, x: 2 })
    const keyB = generateRequestKey('/items/', 'POST', { a: 1, b: 2 }, { x: 2, y: 1 })
    const keyC = generateRequestKey('/items/', 'POST', { a: 1, b: 2 }, { x: 9, y: 1 })
    expect(keyA).toBe(keyB)
    expect(keyA).not.toBe(keyC)

    // Date 实例不得碰撞为相同 "{}"
    const dateKey1 = generateRequestKey('/stats/', 'GET', {
      from: new Date('2026-01-01T00:00:00Z'),
    })
    const dateKey2 = generateRequestKey('/stats/', 'GET', {
      from: new Date('2026-12-31T00:00:00Z'),
    })
    expect(dateKey1).not.toBe(dateKey2)
  })

  it('detects FormData and binary buffers', () => {
    expect(isBinaryPayload(new FormData())).toBe(true)
    expect(isBinaryPayload(new Uint8Array([1, 2, 3]))).toBe(true)
    expect(isBinaryPayload({ plain: true })).toBe(false)
  })

  it('keeps active request intact when reject-new duplicate completes', () => {
    const first = cancelManager.addPendingRequest('/orders/', 'POST', undefined, 'reject-new', {
      id: 1,
    })
    const duplicate = cancelManager.addPendingRequest('/orders/', 'POST', undefined, 'reject-new', {
      id: 1,
    })
    expect(first.registered).toBe(true)
    expect(duplicate.registered).toBe(false)
    expect(duplicate.controller.signal.aborted).toBe(true)

    cancelManager.clearByKey(duplicate.requestKey, duplicate.controller)
    expect(cancelManager.isPending('/orders/', 'POST', undefined, { id: 1 })).toBe(true)

    cancelManager.clearByKey(first.requestKey, first.controller)
    expect(cancelManager.isPending('/orders/', 'POST', undefined, { id: 1 })).toBe(false)
  })

  it('cancelRouteRequests cancels page requests while preserving global requests', () => {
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
    expect(pageReq.controller.signal.aborted).toBe(true)
    expect(globalReq.controller.signal.aborted).toBe(false)
  })
})

describe('CacheManager & JWT payload namespace', () => {
  it('deep-clones cached objects and enforces LRU eviction', () => {
    cacheManager.set('profile', { user: { name: 'alice' } }, 60_000)
    const firstRead = cacheManager.get<{ user: { name: string } }>('profile')
    expect(firstRead?.user.name).toBe('alice')
    if (firstRead) firstRead.user.name = 'mutated'
    expect(cacheManager.get<{ user: { name: string } }>('profile')?.user.name).toBe('alice')

    cacheManager.clear()
    for (let idx = 0; idx < 200; idx += 1) {
      cacheManager.set(`k-${idx}`, idx, 60_000)
    }
    expect(cacheManager.get('k-0')).toBe(0)
    cacheManager.set('k-200', 200, 60_000)
    expect(cacheManager.has('k-0')).toBe(true)
    expect(cacheManager.has('k-1')).toBe(false)
  })

  it('decodes UTF-8 JWT payload and aligns auth cache namespace across refreshes', async () => {
    const { buildAuthCacheNamespace, parseTokenPayload } = await import('@/api/core/request-client')
    const payload = {
      token_type: 'access',
      user_id: 42,
      token_version: 3,
      username: '中文用户',
    }
    const token1 = `${encodeJwtSegment({ alg: 'HS256' })}.${encodeJwtSegment(payload)}.sig1`
    const token2 = `${encodeJwtSegment({ alg: 'HS256' })}.${encodeJwtSegment({ ...payload, jti: 'new' })}.sig2`

    expect(parseTokenPayload(token1)?.user_id).toBe(42)
    expect(buildAuthCacheNamespace(token1)).toBe('auth:default:42:3')
    expect(buildAuthCacheNamespace(token1)).toBe(buildAuthCacheNamespace(token2))
  })

  it('prevents stale in-flight write-back after logout and supports prefix invalidation', () => {
    const epochBeforeLogout = cacheManager.getEpoch()
    cacheManager.clear()
    cacheManager.set('auth:default:1:1:GET_/orders/_', { list: [1] }, 60_000, epochBeforeLogout)
    expect(cacheManager.get('auth:default:1:1:GET_/orders/_')).toBeNull()

    cacheManager.set('auth:default:1:1:GET_/orders/_', { list: [2] }, 60_000)
    cacheManager.set('auth:default:1:1:GET_/orders-archive/_', { list: [9] }, 60_000)
    const epochBeforeInvalidate = cacheManager.getEpoch()
    cacheManager.invalidateByPrefix('/orders')
    expect(cacheManager.get('auth:default:1:1:GET_/orders/_')).toBeNull()
    expect(cacheManager.get('auth:default:1:1:GET_/orders-archive/_')).toEqual({ list: [9] })
    // 失效时推进 epoch，阻断旧在途 GET 回写脏数据
    cacheManager.set('auth:default:1:1:GET_/orders/_', { list: [0] }, 60_000, epochBeforeInvalidate)
    expect(cacheManager.get('auth:default:1:1:GET_/orders/_')).toBeNull()
  })
})

describe('401 errorCode routing & error monitor', () => {
  it('only refreshes on AUTH_TOKEN_EXPIRED and does not logout on retry business failure', async () => {
    const { handleResolvedApiError } = await import('@/api/core/error-handler')
    const { tokenRefreshManager } = await import('@/auth/token-refresh')

    const refreshSpy = vi
      .spyOn(tokenRefreshManager, 'handleRefresh')
      .mockResolvedValue('fresh-token')
    const redirectSpy = vi
      .spyOn(tokenRefreshManager, 'redirectToLogin')
      .mockImplementation(() => undefined)

    const businessError = new ApiError(
      ErrorType.HTTP_ERROR,
      '参数不合法',
      400,
      400,
      undefined,
      undefined,
      'rid-400',
      { code: ERROR_CODE.VALIDATION_ERROR, detail: 'name: 必填', fieldErrors: { name: ['必填'] } }
    )
    const fakeAxios = {
      request: vi.fn().mockRejectedValueOnce(businessError),
    }

    await expect(
      handleResolvedApiError({
        config: { url: '/items/', method: 'post' },
        axiosInstance: fakeAxios as never,
        enableTokenRefresh: true,
        status: 401,
        code: 401,
        error: { code: ERROR_CODE.AUTH_TOKEN_EXPIRED, detail: '访问令牌已过期' },
        message: 'access_token 已过期',
        errorType: ErrorType.HTTP_ERROR,
      })
    ).rejects.toBe(businessError)

    expect(refreshSpy).toHaveBeenCalledTimes(1)
    expect(redirectSpy).not.toHaveBeenCalled()
    expect(businessError.getFieldError('name')).toBe('必填')

    await expect(
      handleResolvedApiError({
        config: { url: '/auth/user/', method: 'get' },
        axiosInstance: fakeAxios as never,
        enableTokenRefresh: true,
        status: 401,
        code: 401,
        error: { code: ERROR_CODE.AUTH_USER_DISABLED, detail: '账号已停用' },
        message: '账号已停用',
        errorType: ErrorType.HTTP_ERROR,
      })
    ).rejects.toThrow('账号已停用')

    expect(refreshSpy).toHaveBeenCalledTimes(1)
    expect(redirectSpy).toHaveBeenCalledTimes(1)
  })

  it('preserves login state when token refresh fails due to transient network or 503 error', async () => {
    const { handleResolvedApiError } = await import('@/api/core/error-handler')
    const { classifyRefreshError, tokenRefreshManager } = await import('@/auth/token-refresh')

    const transientNetworkError = new ApiError(ErrorType.NETWORK_ERROR, '网络连接异常，请稍后重试')
    const refreshSpy = vi
      .spyOn(tokenRefreshManager, 'handleRefresh')
      .mockRejectedValueOnce(transientNetworkError)
    const redirectSpy = vi
      .spyOn(tokenRefreshManager, 'redirectToLogin')
      .mockImplementation(() => undefined)

    await expect(
      handleResolvedApiError({
        config: { url: '/auth/user/', method: 'get' },
        axiosInstance: { request: vi.fn() } as never,
        enableTokenRefresh: true,
        status: 401,
        code: 401,
        error: { code: ERROR_CODE.AUTH_TOKEN_EXPIRED, detail: '访问令牌已过期' },
        message: 'access_token 已过期',
        errorType: ErrorType.HTTP_ERROR,
      })
    ).rejects.toBe(transientNetworkError)

    expect(refreshSpy).toHaveBeenCalledTimes(1)
    expect(redirectSpy).not.toHaveBeenCalled()

    // 验证 classifyRefreshError 区分 503 临时故障与 401 明确过期
    const fake503 = Object.assign(new Error('Service Unavailable'), {
      isAxiosError: true,
      response: { status: 503, data: { code: 503, message: '服务暂不可用' }, headers: {} },
    })
    const classified503 = classifyRefreshError(fake503)
    expect(classified503.status).toBe(503)
    expect(classified503.errorCode).not.toBe(ERROR_CODE.AUTH_REFRESH_INVALID)

    const fake401 = Object.assign(new Error('Unauthorized'), {
      isAxiosError: true,
      response: { status: 401, data: { code: 401, message: '刷新令牌失效' }, headers: {} },
    })
    const classified401 = classifyRefreshError(fake401)
    expect(classified401.errorCode).toBe(ERROR_CODE.AUTH_REFRESH_INVALID)
  })

  it('evaluates route guards, chunk recovery and error reporting', () => {
    expect(
      evaluateRouteAccess(
        { path: '/admin', fullPath: '/admin', meta: { roles: ['admin'] } },
        { isAuthenticated: true, roles: ['member'] }
      )
    ).toBe('/403')

    // Open Redirect 严格拦截: 阻断 //evil.com、/\evil.com、控制字符与登录页循环
    expect(sanitizeRedirect('/profile?tab=1')).toBe('/profile?tab=1')
    expect(sanitizeRedirect('//evil.com')).toBe('/')
    expect(sanitizeRedirect('/\\evil.com')).toBe('/')
    expect(sanitizeRedirect('/\t/evil.com')).toBe('/')
    expect(sanitizeRedirect('/signup_login')).toBe('/')

    // 监控 URL 敏感参数脱敏
    expect(
      sanitizeUrlForMonitor('https://app.example.com/reset?reset_token=secret123&page=1')
    ).toBe('https://app.example.com/reset?reset_token=***&page=1')

    expect(
      isChunkLoadError(new TypeError('Failed to fetch dynamically imported module: /x.js'))
    ).toBe(true)

    const reload = vi.fn()
    const storageMap = new Map<string, string>()
    const storage = {
      getItem: (k: string) => storageMap.get(k) ?? null,
      setItem: (k: string, v: string) => {
        storageMap.set(k, v)
      },
    }
    expect(
      tryRecoverFromChunkError({ storage, reload, targetPath: '/signup_login', now: () => 10_000 })
    ).toBe(true)
    expect(reload).toHaveBeenLastCalledWith('/signup_login')
    expect(tryRecoverFromChunkError({ storage, reload, now: () => 15_000 })).toBe(false)
    expect(tryRecoverFromChunkError({ storage, reload, now: () => 50_000 })).toBe(true)
    // 达到 MAX_RELOAD_ATTEMPTS=2 上限后，即使超过 30 秒也不再无限循环刷新
    expect(tryRecoverFromChunkError({ storage, reload, now: () => 120_000 })).toBe(false)
    expect(reload).toHaveBeenCalledTimes(2)

    const captured: FrontendErrorEvent[] = []
    setErrorReporter(event => captured.push(event))
    try {
      expect(reportFrontendError(new ApiError(ErrorType.CANCEL_ERROR, '取消'))).toBeNull()
      reportFrontendError(
        new ApiError(ErrorType.HTTP_ERROR, '失败', 500, 500, undefined, undefined, 'rid-500', {
          code: ERROR_CODE.INTERNAL_ERROR,
          detail: '失败',
        }),
        'vue',
        'render'
      )
      expect(captured).toHaveLength(1)
      expect(captured[0]?.requestId).toBe('rid-500')
    } finally {
      setErrorReporter(null)
    }
  })
})
