// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

// Process helpers. Adapted from Smart Classroom's win-proc.cjs; only the pieces
// the single-backend desktop app needs.

const net = require('net');
const { execFile, spawn, spawnSync } = require('child_process');

const isWindows = process.platform === 'win32';

/** Run to completion, never rejects. */
function run(file, args, { timeout = 20000, cwd, env } = {}) {
  return new Promise((resolve) => {
    execFile(file, args, { timeout, cwd, env, windowsHide: true, maxBuffer: 16 * 1024 * 1024 }, (error, stdout, stderr) => {
      resolve({ ok: !error, code: error?.code, stdout: (stdout || '').trim(), stderr: (stderr || '').trim() });
    });
  });
}

/**
 * Spawn and forward every output line to `onLine`. Resolves with the exit code.
 * stdout and stderr are merged; a trailing partial line is flushed on exit.
 */
function stream(file, args, { cwd, env, onLine } = {}) {
  return new Promise((resolve, reject) => {
    let child;
    try {
      child = spawn(file, args, { cwd, env, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
    } catch (error) {
      reject(error);
      return;
    }
    const buffers = { stdout: '', stderr: '' };
    const pump = (name) => (chunk) => {
      buffers[name] += chunk.toString();
      let index;
      while ((index = buffers[name].search(/\r\n|\n|\r/)) !== -1) {
        const line = buffers[name].slice(0, index);
        buffers[name] = buffers[name].slice(index + (buffers[name][index] === '\r' && buffers[name][index + 1] === '\n' ? 2 : 1));
        if (line.trim()) onLine?.(line);
      }
    };
    child.stdout.on('data', pump('stdout'));
    child.stderr.on('data', pump('stderr'));
    child.on('error', reject);
    child.on('close', (code) => {
      for (const rest of Object.values(buffers)) if (rest.trim()) onLine?.(rest);
      resolve(code);
    });
  });
}

function isAlive(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    return error.code === 'EPERM';
  }
}

/** Kill a process and its descendants (uvicorn may have a reloader/worker tree). */
async function killTree(pid) {
  if (!Number.isInteger(pid) || pid <= 0) return false;
  if (isWindows) {
    const { ok } = await run('taskkill.exe', ['/PID', String(pid), '/T', '/F']);
    return ok;
  }
  try {
    process.kill(-pid, 'SIGKILL');
    return true;
  } catch {
    try {
      process.kill(pid, 'SIGKILL');
      return true;
    } catch {
      return false;
    }
  }
}

/** Synchronous variant for process 'exit' handlers, where no await is possible. */
function killTreeSync(pid) {
  if (!Number.isInteger(pid) || pid <= 0) return;
  if (isWindows) {
    spawnSync('taskkill.exe', ['/PID', String(pid), '/T', '/F'], { windowsHide: true });
  } else {
    try { process.kill(-pid, 'SIGKILL'); } catch { try { process.kill(pid, 'SIGKILL'); } catch { /* gone */ } }
  }
}

/** An unused loopback TCP port, chosen by the OS. */
function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}

module.exports = { isWindows, run, stream, isAlive, killTree, killTreeSync, freePort };
