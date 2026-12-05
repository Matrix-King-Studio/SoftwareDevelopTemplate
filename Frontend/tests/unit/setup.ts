import { initializeRuntimeConfig } from '@/config/runtime'

// 在加载任何依赖 API_CONFIG 的测试模块之前初始化开发环境运行时配置
await initializeRuntimeConfig({ development: true, apiBaseUrl: '/api' })
