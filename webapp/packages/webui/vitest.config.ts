import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import { fileURLToPath } from 'node:url';

export default defineConfig({
  plugins: [react()],
  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: './src/test/setup.ts',
    coverage: {
      provider: 'v8',
      reporter: ['text', 'json', 'html', 'lcov'],
      exclude: [
        'node_modules/',
        'src/test/',
        '**/*.config.*',
        '**/*.spec.*',
        '**/*.test.*',
        '**/dist/',
        '**/build/',
        'src/main.jsx',
        'src/App.jsx',
        'src/pages/**/*',
        'src/contexts/**/*',
        'src/extensions/**/*',
        'src/theme.js',
        'src/config.js',
      ],
      // Coverage counts only files imported by tests (vitest 5, v8 provider).
      //
      // Set just under the values measured on 2026-12-10: statements 63.9,
      // lines 64.7, functions 62.6, branches 60.0. They fell from 2026-11-16
      // (65.7/66.9/66.5/63.7): only files that tests import are counted, so
      // a new test that imports a little-tested file lowers the totals.
      // Raise these as tests are added.
      // Weakest areas: authService (6% lines), agentService (6%),
      // viewAsService (0%), GuidanceView (9%), userService (54%).
      thresholds: {
        lines: 64,
        functions: 62,
        branches: 59,
        statements: 63,
      },
    },
    include: ['**/*.{test,spec}.{js,jsx,ts,tsx}'],
    exclude: ['node_modules', 'dist', 'build', '.idea', '.git', '.cache'],
  },
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
});
