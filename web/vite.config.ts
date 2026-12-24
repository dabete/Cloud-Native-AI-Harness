import react from "@vitejs/plugin-react"
import { defineConfig } from "vite"

const app = "http://localhost:8000"

export default defineConfig({
  plugins: [react()],
  build: { assetsInlineLimit: 0 },  // the page's safety rules allow files, not data: addresses
  // for `npm run dev`. Without changeOrigin, the app sees the page's own address and accepts it.
  server: { proxy: { "/events": app, "/coder-tasks": app, "/keys": app, "/ai-settings": app, "/project": app } },
})
