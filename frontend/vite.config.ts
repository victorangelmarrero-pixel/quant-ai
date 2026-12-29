import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": (globalThis as { process?: { env: Record<string, string> } }).process?.env.QUANT_API ?? "http://127.0.0.1:8765" } },
  build: { chunkSizeWarningLimit: 4000 },
});
