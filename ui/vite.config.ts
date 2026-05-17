import path from 'path'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  server: {
    proxy: {
      // Auth API routes
      '/auth': 'http://localhost:8000',

      // Organization / admin API routes
      '/orgs': 'http://localhost:8000',
      '/roles': 'http://localhost:8000',
      '/users': 'http://localhost:8000',
      '/endpoints': 'http://localhost:8000',
      '/health': 'http://localhost:8000',
      '/mfa': 'http://localhost:8000',
      '/admin': 'http://localhost:8000',

      // OAuth API endpoints only — NOT /oauth/consent (that is the SPA consent page)
      '/oauth/authorize': 'http://localhost:8000',
      '/oauth/token': 'http://localhost:8000',
      '/oauth/userinfo': 'http://localhost:8000',
      '/oauth/introspect': 'http://localhost:8000',
      '/oauth/revoke': 'http://localhost:8000',

      // OIDC discovery
      '/.well-known': 'http://localhost:8000',
    },
  },
  build: {
    outDir: '../auth-service/static',
    emptyOutDir: true,
  },
})
