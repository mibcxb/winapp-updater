import { defineConfig } from "vite";
import { sveltekit } from "@sveltejs/kit/vite";

export default defineConfig({
  plugins: [sveltekit()],
  server: {
    port: 1430,
    host: "127.0.0.1",
    proxy: {
      "/management/api": "http://127.0.0.1:8000",
    },
  },
});
