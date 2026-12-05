import type { Router, RouteLocationRaw } from 'vue-router'
import { cancelManager } from '@/utils/request-cancel'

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
    const rawRedirect = typeof to.query?.redirect === 'string' ? to.query.redirect : ''
    const safeRedirect =
      rawRedirect.startsWith('/') && !rawRedirect.startsWith('//') ? rawRedirect : '/'
    return safeRedirect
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
