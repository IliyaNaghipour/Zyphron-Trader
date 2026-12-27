import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "dist",
    emptyOutDir: true,
    sourcemap: false,
    minify: "esbuild",
    rollupOptions: {
      output: {
        manualChunks(id) {
          const norm = id.replace(/\\/g, "/");
          if (norm.includes("/node_modules/lightweight-charts/") || norm.includes("/node_modules/@tradingview/lwc-toolkit/")) {
            return "vendor-charts";
          }
          if (norm.includes("/node_modules/react/") || norm.includes("/node_modules/react-dom/") || norm.includes("/node_modules/scheduler/")) {
            return "vendor-react";
          }
        },
      },
    },
  },
});
