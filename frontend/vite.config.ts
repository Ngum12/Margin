/// <reference types="vitest/config" />
import { availableParallelism } from "node:os";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const backendUrl = process.env.MARGIN_BACKEND_URL ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "dist",
    // Inline nothing from remote origins; every asset is emitted locally.
    assetsInlineLimit: 0,
  },
  server: {
    proxy: {
      "/api": backendUrl,
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    restoreMocks: true,
    testTimeout: 15000,
    // The default (one worker per logical core, less one) oversubscribed hybrid laptop CPUs:
    // the same tests took several times the CPU time and the slowest passed the 15 s timeout.
    // Half the logical cores, at most 4, kept every test well inside it. Timeouts unchanged.
    maxWorkers: Math.max(1, Math.min(4, Math.floor(availableParallelism() / 2))),
    // Let tokens.test.ts read the design tokens (other stylesheets stay stubbed in tests).
    css: { include: [/tokens\.css/] },
  },
});
