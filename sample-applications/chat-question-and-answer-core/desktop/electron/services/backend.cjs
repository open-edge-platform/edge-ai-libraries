// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

// Supervises the one backend process: `python -m uvicorn app.server:app` run
// from the bundled source with the venv created by setup.cjs. Output lines go
// to a log file and to `onLine` (the splash shows them while models download).

const fs = require('fs');
const http = require('http');
const { spawn } = require('child_process');

const paths = require('./paths.cjs');
const proc = require('./win-proc.cjs');
const proxy = require('./proxy.cjs');

const HOST = '127.0.0.1';

function backendEnv(port) {
  return {
    // Proxy for model downloads (if configured) and telemetry opt-outs.
    ...proxy.childEnv(),
    // Relocate everything the backend writes (app/config.py reads these).
    CHATQNA_MODEL_CACHE_DIR: paths.modelCacheDir(),
    CHATQNA_DOCUMENTS_DIR: paths.documentsDir(),
    CHATQNA_DEFAULT_MODEL_CONFIG: paths.defaultModelConfig(),
    CHATQNA_MODEL_CONFIG_PATH: paths.userModelConfig(),
    INDEX_DIR: process.env.INDEX_DIR ?? paths.indexDir(),
    // Hugging Face: keep the hub cache and remote-code modules out of %USERPROFILE%.
    HF_HOME: paths.hfHome(),
    HF_HUB_DISABLE_SYMLINKS_WARNING: '1',
    PYTHONUNBUFFERED: '1',
    PYTHONUTF8: '1',
    CHATQNA_BACKEND_PORT: String(port),
  };
}

class Backend {
  constructor() {
    this.child = null;
    this.port = null;
    this.exit = null;
    this.logStream = null;
  }

  get pid() {
    return this.child?.pid ?? null;
  }

  get running() {
    return !!this.child && this.exit === null;
  }

  /**
   * Spawn the backend on `port`. Resolves once the process has been started
   * (not once it is healthy; see waitHealthy).
   */
  start({ python, port, onLine }) {
    if (this.running) throw new Error('backend already running');
    this.port = port;
    this.exit = null;
    this.logStream = fs.createWriteStream(paths.backendLog(), { flags: 'a' });
    this.logStream.write(`\n==== ${new Date().toISOString()} start ${python} (port ${port}) ====\n`);

    const args = ['-m', 'uvicorn', 'app.server:app', '--host', HOST, '--port', String(port)];
    this.child = spawn(python, args, {
      cwd: paths.backendHome(),
      env: backendEnv(port),
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    });

    const buffers = { stdout: '', stderr: '' };
    const pump = (name) => (chunk) => {
      buffers[name] += chunk.toString();
      let index;
      while ((index = buffers[name].search(/\r\n|\n|\r/)) !== -1) {
        const line = buffers[name].slice(0, index);
        buffers[name] = buffers[name].slice(index + (buffers[name][index] === '\r' && buffers[name][index + 1] === '\n' ? 2 : 1));
        if (!line.trim()) continue;
        this.logStream?.write(`${line}\n`);
        onLine?.(line);
      }
    };
    this.child.stdout.on('data', pump('stdout'));
    this.child.stderr.on('data', pump('stderr'));
    this.child.on('error', (error) => {
      this.exit = { code: null, error: error.message };
      this.logStream?.write(`spawn error: ${error.message}\n`);
    });
    this.child.on('close', (code, signal) => {
      this.exit = { code, signal };
      this.logStream?.write(`==== exited code=${code} signal=${signal} ====\n`);
      this.logStream?.end();
      this.logStream = null;
    });
  }

  /** Poll GET /health until it answers 200, the process dies, or the timeout passes. */
  waitHealthy({ timeoutMs = 60 * 60 * 1000, intervalMs = 2000, signal } = {}) {
    const url = `http://${HOST}:${this.port}/health`;
    const deadline = Date.now() + timeoutMs;
    return new Promise((resolve, reject) => {
      const tick = () => {
        if (signal?.aborted) return reject(new Error('cancelled'));
        if (this.exit) {
          return reject(new Error(this.exit.error
            ? `The backend could not be started: ${this.exit.error}`
            : `The backend exited during startup (code ${this.exit.code}). See ${paths.backendLog()}.`));
        }
        if (Date.now() > deadline) return reject(new Error('Timed out waiting for the backend to become healthy.'));
        const req = http.get(url, { timeout: 1500 }, (res) => {
          res.resume();
          if (res.statusCode === 200) return resolve();
          setTimeout(tick, intervalMs);
        });
        req.on('timeout', () => req.destroy());
        req.on('error', () => setTimeout(tick, intervalMs));
      };
      tick();
    });
  }

  async stop() {
    const pid = this.pid;
    if (!pid || this.exit) return;
    await proc.killTree(pid);
  }

  stopSync() {
    const pid = this.pid;
    if (pid && !this.exit) proc.killTreeSync(pid);
  }
}

module.exports = { Backend, HOST };
