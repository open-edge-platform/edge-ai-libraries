// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

// Builds ../ui for the desktop app.
//
// The UI reads the backend origin from VITE_BACKEND_URL at build time
// (ui/src/config.ts). The desktop app serves the UI and the backend from one
// loopback origin (electron/server.cjs) and proxies /api/* to the backend, so
// the UI is built with the relative prefix "/api". No change to ui/ is needed.

const { spawnSync } = require('child_process');
const fs = require('fs');
const path = require('path');

const uiDir = path.resolve(__dirname, '..', '..', 'ui');
const npm = process.platform === 'win32' ? 'npm.cmd' : 'npm';

function run(args, extraEnv = {}) {
  const result = spawnSync(npm, args, {
    cwd: uiDir,
    stdio: 'inherit',
    shell: process.platform === 'win32',
    env: { ...process.env, ...extraEnv },
  });
  if (result.error || result.status !== 0) {
    console.error(`\nbuild-ui: \`npm ${args.join(' ')}\` failed in ${uiDir}`);
    process.exit(result.status || 1);
  }
}

if (!fs.existsSync(path.join(uiDir, 'node_modules'))) {
  console.log('build-ui: installing UI dependencies (npm ci)');
  run(['ci', '--no-audit', '--no-fund']);
}

console.log('build-ui: vite build with VITE_BACKEND_URL=/api');
run(['run', 'build'], { VITE_BACKEND_URL: '/api' });

if (!fs.existsSync(path.join(uiDir, 'dist', 'index.html'))) {
  console.error('build-ui: ui/dist/index.html not found after build');
  process.exit(1);
}
console.log(`build-ui: ok -> ${path.join(uiDir, 'dist')}`);
