import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// W trybie dev UI działa na :5173, a /api przekierowujemy do backendu na :8000.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: { "/api": "http://127.0.0.1:8000" },
  },
  build: { outDir: "dist", sourcemap: false },
});
