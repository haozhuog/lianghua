import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// base './'：静态页由 FastAPI 从根路径提供，打包进 exe 后也不依赖绝对路径
export default defineConfig({
  base: './',
  plugins: [vue()],
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    chunkSizeWarningLimit: 2000,
  },
  server: {
    port: 5173,
    proxy: { '/api': 'http://127.0.0.1:8765' },
  },
})
