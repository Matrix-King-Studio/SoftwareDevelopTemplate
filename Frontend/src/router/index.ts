import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'

const routes: RouteRecordRaw[] = [
  {
    path: '/',
    name: 'index',
    component: () => import('@/views/Index.vue'),
    meta: { title: '首页' },
  },
  {
    path: '/signup_login',
    name: 'login',
    component: () => import('@/views/account/SignupLogin.vue'),
    meta: { title: '登录与注册', guestOnly: true },
  },
  {
    path: '/403',
    name: 'forbidden',
    component: () => import('@/views/error/Forbidden.vue'),
    meta: { title: '无权限访问' },
  },
  {
    path: '/:pathMatch(.*)*',
    name: 'not-found',
    component: () => import('@/views/error/NotFound.vue'),
    meta: { title: '页面不存在' },
  },
]

const router = createRouter({
  routes,
  history: createWebHistory(),
})

export default router
