import type { Router, RouteLocationRaw } from 'vue-router'
import { cancelManager } from '@/api/core/request-cancel'

declare module 'vue-router' {
  interface RouteMeta {
    /** 页面标题 */
    title?: string
    /** 是否要求已登录 */
    requiresAuth?: boolean
    /** 仅允许未登录访客访问（如登录页） */
    guestOnly?: boolean
    /** 访问该页面所需的角色白名单（满足任一即可） */
    roles?: readonly string[]
  }
}

export interface RouteAuthSnapshot {
  isAuthenticated: boolean
  roles?: readonly string[]
}

export interface RouteGuardTarget {
  path: string
  fullPath: string
  meta: {
    requiresAuth?: boolean
    guestOnly?: boolean
    roles?: readonly string[]
  }
  query?: Record<string, unknown>
}

const LOGIN_PATH = '/signup_login'
const FORBIDDEN_PATH = '/403'
const DISALLOWED_REDIRECT_PATHS = new Set([LOGIN_PATH, FORBIDDEN_PATH])
// eslint-disable-next-line no-control-regex
const UNSAFE_REDIRECT_CHARS = /[\u0000-\u001f\u007f\\]/

/**
 * 严格校验站内回跳路径，防御 Open Redirect（含 //evil.com、/\evil.com、控制字符与重定向环）
 */
export function sanitizeRedirect(raw: unknown, fallback = '/'): string {
  if (typeof raw !== 'string') return fallback
  const trimmed = raw.trim()
  if (!trimmed || !trimmed.startsWith('/') || trimmed.startsWith('//')) {
    return fallback
  }
  if (UNSAFE_REDIRECT_CHARS.test(trimmed)) {
    return fallback
  }

  try {
    const baseOrigin =
      typeof window !== 'undefined' && window.location?.origin
        ? window.location.origin
        : 'http://localhost'
    const parsed = new URL(trimmed, baseOrigin)
    if (parsed.origin !== baseOrigin) {
      return fallback
    }
    if (DISALLOWED_REDIRECT_PATHS.has(parsed.pathname)) {
      return fallback
    }
    return `${parsed.pathname}${parsed.search}${parsed.hash}`
  } catch {
    return fallback
  }
}

/**
 * 校验目标路由访问权限（纯函数，便于单测直接覆盖所有鉴权分支）
 *
 * 返回 `true` 表示放行，返回 `RouteLocationRaw` 表示重定向。
 */
export function evaluateRouteAccess(
  to: RouteGuardTarget,
  auth: RouteAuthSnapshot
): true | RouteLocationRaw {
  if (to.meta.requiresAuth && !auth.isAuthenticated) {
    const query: Record<string, string> = {}
    if (to.fullPath && to.fullPath !== '/' && to.path !== LOGIN_PATH) {
      query.redirect = to.fullPath
    }
    return { path: LOGIN_PATH, query }
  }

  if (to.meta.guestOnly && auth.isAuthenticated) {
    return sanitizeRedirect(to.query?.redirect)
  }

  if (to.meta.roles && to.meta.roles.length > 0) {
    if (!auth.isAuthenticated) {
      return { path: LOGIN_PATH, query: { redirect: to.fullPath } }
    }
    const userRoles = new Set(auth.roles ?? [])
    const matched = to.meta.roles.some(role => userRoles.has(role))
    if (!matched) {
      return FORBIDDEN_PATH
    }
  }

  return true
}

/** 为 Vue Router 挂载全局前置/后置守卫：请求取消、鉴权拦截与页面标题更新 */
export function setupRouterGuards(
  router: Router,
  getAuthSnapshot: () => RouteAuthSnapshot,
  appTitle = 'AppTemplate'
): void {
  router.beforeEach((to, from) => {
    // 仅在真正发生路径跳转时取消上一页的可取消页面级请求
    if (from.fullPath && to.fullPath !== from.fullPath) {
      cancelManager.cancelRouteRequests(`路由切换(${from.path} -> ${to.path})`)
    }

    return evaluateRouteAccess(to, getAuthSnapshot())
  })

  router.afterEach(to => {
    if (typeof document !== 'undefined') {
      const pageTitle = typeof to.meta.title === 'string' ? to.meta.title.trim() : ''
      document.title = pageTitle ? `${pageTitle} - ${appTitle}` : appTitle
    }
  })
}
