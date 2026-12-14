import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// 构建产物由 Flask 的既有 static 处理器伺服（static_folder="webstatic"）。
export default defineConfig({
  plugins: [react(), tailwindcss()],

  // `@/x` → `src/x`。与 tsconfig.json 的 paths 成对存在：
  // tsconfig 管类型检查，这里管打包解析，少一边就是「tsc 过、build 挂」。
  // 写 '/src' 而不是 fileURLToPath(...)：前导斜杠由 Vite 自己按项目根解析，
  // 不必为一行别名把 @types/node 拉进来（拉进来 setTimeout 就变 Node 口径了）。
  resolve: {
    alias: { '@': '/src' },
  },

  // 必须是**绝对路径**。写 './' 时，/app/review/2026-08 这种深层路由一刷新，
  // 浏览器会以 /app/review/ 为基准去找资源 → 404 白屏。
  base: '/static/app/',

  build: {
    outDir: '../scripts/webstatic/app',
    emptyOutDir: true,
    // 离线零 CDN：依赖全部打进 bundle，不留任何外部请求
    assetsInlineLimit: 0,
    sourcemap: false,
  },

  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:5001',
        // 两个头都要改，缺一个照样「读全对、写全 403」：
        //   headers.Origin  伪造 **Origin** 头——changeOrigin 不管它。
        //   changeOrigin    改 **Host** 头，让它跟着 target 走。
        // 后端的跨站闸比对的是这两者是否同源（403 的原话：「来源
        // http://127.0.0.1:5001，本机为 localhost:5173」——「本机」取自
        // Host）。只伪造 Origin 的话 Host 还是 dev server 自己的
        // localhost:<端口>，两边对不上，写端点全被拒。
        headers: { Origin: 'http://127.0.0.1:5001' },
        changeOrigin: true,
      },
    },
  },
})
