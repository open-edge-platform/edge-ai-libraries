// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

// Node 25+ exposes its own (file-less, unusable) localStorage global, which
// shadows jsdom's. Turn it off in test workers where the flag is supported.
const noNodeWebStorage = '--no-experimental-webstorage';
const workerExecArgv = process.allowedNodeEnvironmentFlags.has(noNodeWebStorage)
  ? [noNodeWebStorage]
  : [];

export default defineConfig({
  plugins: [react()],
  define: {
    __APP_VERSION__: JSON.stringify('0.0.0-test'),
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: './vitest.setup.ts',
    execArgv: workerExecArgv,
    coverage: {
      provider: 'istanbul',
      exclude: ['dist/**'],
    },
  },
});
