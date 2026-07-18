import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    // Must match CORS_ORIGINS in backend/.env. strictPort: fail loudly
    // instead of drifting to 5174, which the backend's CORS would reject.
    port: 5173,
    strictPort: true,
  }
})
