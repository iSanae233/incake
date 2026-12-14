import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],

  resolve: {
    alias: { '@': '/src' },
  },

  base: '/static/app/',

  build: {
    outDir: '../scripts/webstatic/app',
    emptyOutDir: true,
    assetsInlineLimit: 0,
    sourcemap: false,
  },

  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:5001',
        headers: { Origin: 'http://127.0.0.1:5001' },
        changeOrigin: true,
      },
    },
  },
})
