import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

declare const process: { env: Record<string, string | undefined> };  // Node globals, without adding @types/node

export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/v1": process.env.API_URL ?? "http://localhost:8000" } },  // E2E points this at the test backend
});
