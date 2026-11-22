import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// In development the backend runs on :8000 and is reached through /api,
// the same path nginx uses in production.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: process.env.VITE_BACKEND_URL || 'http://localhost:8000',
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/api/, ''),
      },
    },
  },
  test: { environment: 'node' },
})
