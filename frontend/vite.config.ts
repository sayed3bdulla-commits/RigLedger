/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// In development the SPA runs on :5173 and proxies /api to the FastAPI server, so the
// browser sees one origin (same-origin cookies, no CORS). In production Nginx does this.
export default defineConfig({
  plugins: [react()],
  server: {
    // Listen on all interfaces so phones/PCs on the home network or Tailscale can open
    // http://<this-pc-ip>:5173. The API itself stays on 127.0.0.1:8000 behind this proxy.
    host: true,
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: false,
        configure: (proxy) => {
          // The API only trusts the localhost dev origin. When the page was opened via a
          // LAN/Tailscale IP, the browser sends Origin http://<ip>:5173. Rewrite it only when
          // it is the same origin as the page itself (Origin host == Host header), so
          // cross-site requests are still rejected by the API's origin guard.
          proxy.on("proxyReq", (proxyReq, req) => {
            const origin = req.headers.origin;
            const host = req.headers.host;
            if (origin && host && origin === `http://${host}`) {
              proxyReq.setHeader("origin", "http://127.0.0.1:5173");
            }
          });
        },
      },
    },
  },
  build: {
    sourcemap: false,
    chunkSizeWarningLimit: 900,
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    css: false,
  },
});
