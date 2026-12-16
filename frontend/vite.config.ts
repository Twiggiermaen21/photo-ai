import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// W trybie dev UI działa na :5173, a /api przekierowujemy do backendu na :8473.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: { "/api": "http://127.0.0.1:8473" },
  },
  build: { outDir: "dist", sourcemap: false },
});
