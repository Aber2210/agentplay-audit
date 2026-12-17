import path from 'node:path';
import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

// `base: './'` keeps every asset URL relative, so the built `dist/` can be
// served from any path (the Python CLI mounts it wherever it likes).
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
      exclude: ['src/**/*.test.{ts,tsx}', 'src/**/*.d.ts'],
      // Floors sit a few points under the measured baseline (~91.7% statements,
      // 80.2% branches, 89.0% functions, 93.2% lines) so ordinary churn does not
      // fail CI while a real coverage regression does.
      thresholds: {
        statements: 88,
        branches: 76,
        functions: 85,
        lines: 89,
      },
    },
  },
});
