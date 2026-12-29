// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

// Exports the backend's locked dependencies (uv.lock, `openvino` group) as a
// pip requirements file. The installed app has no uv; it creates a venv with
// the system Python and installs this file with pip (electron/services/setup.cjs).
//
// Output: desktop/build/requirements.txt (bundled as resources/backend/requirements.txt).

const { spawnSync } = require('child_process');
const fs = require('fs');
const path = require('path');

const projectDir = path.resolve(__dirname, '..', '..');
const outFile = path.resolve(__dirname, '..', 'build', 'requirements.txt');

const result = spawnSync(
  'uv',
  [
    'export',
    '--no-dev',
    '--group', 'openvino',
    '--no-emit-project',
    '--no-hashes',
    '--no-annotate',
    '--format', 'requirements-txt',
    '--output-file', outFile,
  ],
  // No shell: uv is a plain executable, and a shell would re-split paths with spaces.
  { cwd: projectDir, stdio: 'inherit' },
);

if (result.error || result.status !== 0) {
  console.error(
    '\nexport-requirements: `uv export` failed. uv must be on PATH to build the desktop app '
    + '(winget install --id astral-sh.uv -e).',
  );
  process.exit(result.status || 1);
}

const lines = fs.readFileSync(outFile, 'utf8').split(/\r?\n/).filter((l) => l && !l.startsWith('#'));
console.log(`export-requirements: wrote ${lines.length} pins to ${outFile}`);
