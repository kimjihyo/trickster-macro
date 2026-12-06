import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  base: "./",
  plugins: [react()],
  // The item name list for autocomplete (src/data/items.json, ~1 MB) is its own
  // lazily loaded chunk; the app loads it from disk, so the size is fine.
  build: { outDir: "dist", emptyOutDir: true, chunkSizeWarningLimit: 1200 },
  server: { port: 5175, strictPort: true },
});
