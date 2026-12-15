import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev: /api/* -> agent-api (127.0.0.1:28101). Production: nginx trong container làm việc này.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: process.env.AGENT_API ?? "http://127.0.0.1:28101",
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/api/, ""),
      },
    },
  },
});
