import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// During development (`npm run dev`) API calls are proxied to the Python server.
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { '/api': 'http://127.0.0.1:8765' } },
  build: { outDir: 'dist', emptyOutDir: true },
})
