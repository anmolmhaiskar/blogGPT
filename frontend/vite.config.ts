import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      // Same-origin in dev: /api and /health go to FastAPI
      '/api': 'http://localhost:8000',
      '/health': 'http://localhost:8000',
      // Blog pictures (served by FastAPI from backend/media/blogs)
      '/media/blogs': 'http://localhost:8000',
    },
  },
});
