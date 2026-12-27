import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

// 开发期将 /api 代理到 FastAPI 后端（backend/README.md：uvicorn --port 8000）
export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: `http://127.0.0.1:${process.env.LEXFIN_BACKEND_PORT || '8002'}`,
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    chunkSizeWarningLimit: 1000,
    rollupOptions: {
      output: {
        // 拆包控制单 chunk 未压缩体积 < 1MB：既利于浏览器缓存，又可避开
        // Windows 下 esbuild 处理 >1MB 输入写临时文件被杀毒软件锁定的问题；
        // 按依赖层级单向拆分（ep-heavy -> element-plus -> vue-vendor），避免循环 chunk。
        manualChunks(id) {
          if (!id.includes('node_modules')) return
          const normalized = id.replace(/\\/g, '/')
          if (normalized.includes('/@element-plus/icons-vue/')) return 'ep-icons'
          if (normalized.includes('/element-plus/')) {
            // 入口注册文件与顶层重量级组件归入 ep-heavy，只单向依赖基础组件，不形成循环
            if (
              /\/element-plus\/es\/(?:index|component|defaults|make-installer|plugin|components\/index)\.mjs$/.test(
                normalized,
              ) ||
              /\/element-plus\/es\/components\/(?:table|table-v2|date-picker|date-picker-panel|time-picker|tree|tree-v2|tree-select|select-v2|cascader|cascader-panel|transfer|calendar|color-picker|color-picker-panel|upload|descriptions|tour|mention|carousel|menu|tabs|steps|timeline|drawer|message-box|notification|popconfirm|autocomplete)\//.test(
                normalized,
              )
            ) {
              return 'ep-heavy'
            }
            return 'element-plus'
          }
          if (
            normalized.includes('/vue/') ||
            normalized.includes('/@vue/') ||
            normalized.includes('/vue-router/') ||
            normalized.includes('/pinia/') ||
            normalized.includes('/axios/')
          ) {
            return 'vue-vendor'
          }
          return 'vendor'
        },
      },
    },
  },
})
