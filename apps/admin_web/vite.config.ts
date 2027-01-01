import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
export default defineConfig({
  plugins: [vue()],

  server: {
    host: '127.0.0.1',

    port: Number(process.env.ADMIN_WEB_PORT || 15173),

    strictPort: true,

    proxy: {
      '/api': {
        target: 'http://127.0.0.1:' + (process.env.ADMIN_API_PORT || '18000'),

        changeOrigin: true,
      },
    },
  },
})
