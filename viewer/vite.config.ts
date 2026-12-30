import path from 'node:path';
import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

// `base: './'` keeps asset URLs relative to the served directory root.
// Serve `dist/` from a directory URL ending in `/` (runtime `demo/` and logo URLs
// normalize `document.baseURI` to a trailing-slash directory).
// `AGENTPLAY_SERVER` proxies `/api` to a running `agentplay` server in dev.
const server = process.env.AGENTPLAY_SERVER;

export default defineConfig({
  base: './',
  plugins: [react()],
  resolve: {
    alias: { '@': path.resolve(__dirname, './src') },
  },
  server: server ? { proxy: { '/api': server } } : undefined,
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    chunkSizeWarningLimit: 1000,
  },
  test: {
    environment: 'jsdom',
    // Non-UTC on purpose: the server speaks UTC dates, so local-time bugs show.
    env: { TZ: 'America/Los_Angeles' },
    globals: true,
    // Generous timeout: jsdom + coverage suites are CPU-heavy and slow CI
    // runners occasionally need more than the 5s default for one case.
    testTimeout: 15000,
    hookTimeout: 15000,
    include: ['src/**/*.test.{ts,tsx}'],
    coverage: {
      provider: 'v8',
      reporter: ['text-summary'],
      // Text summary only: the temporary v8 files live under reportsDirectory
      // and are removed after reporting; the reports directory itself is not
      // wiped before each run.
      clean: false,
      include: ['src/**/*.{ts,tsx}'],
      exclude: ['src/**/*.test.{ts,tsx}', 'src/**/*.d.ts', 'src/testUtils.ts'],
      // Floors sit a few points under the measured baseline (~95.6% statements,
      // 85.2% branches, 94.6% functions, 96.9% lines) so ordinary churn does not
      // fail CI while a real coverage regression does.
      thresholds: {
        statements: 92,
        branches: 80,
        functions: 90,
        lines: 93,
      },
    },
  },
});
