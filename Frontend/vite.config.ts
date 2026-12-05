import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'

import tailwindcss from '@tailwindcss/vite'

// https://vite.dev/config/
export default defineConfig(({ command, mode }) => {
  const env = loadEnv(mode, process.cwd(), '')

  // dev server 代理目标：优先用专门的代理地址，回退到 API 基础地址
  const proxyTarget = env.VITE_PROXY_API_TARGET || env.VITE_API_BASE_URL || 'http://127.0.0.1:8000'

  return {
    // 开发服务器使用 '/' 保证 History 模式任意深层路由直接访问正常；
    // 生产构建保留 './'，供 Deploy/lib/release.py 将入口重写到 /releases/<releaseId>/ 下。
    base: command === 'serve' ? '/' : './',
    plugins: [vue(), tailwindcss()],
    resolve: {
      alias: {
        '@': '/src',
      },
    },
    server: {
      proxy: {
        '/api': {
          target: proxyTarget,
          changeOrigin: true, // 需要代理跨域
          rewrite: path => path.replace(/^\/api/, ''), // 路径重写，把 '/api' 替换为 ''
        },
      },
    },
  }
})
