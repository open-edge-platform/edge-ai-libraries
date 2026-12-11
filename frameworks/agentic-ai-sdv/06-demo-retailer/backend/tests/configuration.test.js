// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: MIT

const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const { test } = require('node:test');
const vm = require('node:vm');

const demoRoot = path.resolve(__dirname, '../..');
const stackScript = path.join(demoRoot, 'lib/stack-common.sh');

function runSetup(t, {
  database = '', key, existingDatabase = '', existingSettings = '', existingHermesSettings = '',
} = {}) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edgemart-config-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const hermesEnv = path.join(root, 'hermes.env');
  if (key !== undefined) fs.writeFileSync(hermesEnv, `API_SERVER_KEY=${key}\n${existingHermesSettings}`);
  if (existingDatabase || existingSettings) {
    fs.writeFileSync(path.join(root, '.env'),
      `${existingDatabase ? `DB_PASSWORD=${existingDatabase}\n` : ''}${existingSettings}`);
  }
  const result = spawnSync('bash', ['-c', `
    set -euo pipefail
    source "$STACK_SCRIPT"
    STACK_ROOT_DIR="$TEST_ROOT"
    ensure_demo_env
    ensure_demo_env
  `], {
    encoding: 'utf8',
    env: {
      ...process.env, DRY_RUN: '0', DB_PASSWORD: database,
      STACK_SCRIPT: stackScript, TEST_ROOT: root, HERMES_ENV: hermesEnv,
    },
  });
  return { root, hermesEnv, result };
}

test('setup requires a database password and does not create credentials', (t) => {
  const { root, hermesEnv, result } = runSetup(t);
  assert.notEqual(result.status, 0);
  assert.match(result.stderr, /DB_PASSWORD is required/);
  assert.equal(fs.existsSync(hermesEnv), false);
  assert.equal(fs.existsSync(path.join(root, '.env')), false);
});

test('setup requires an existing, nonempty operator-provided Hermes key', (t) => {
  for (const key of [undefined, '']) {
    const { result, root } = runSetup(t, { database: 'test-database-value', key });
    assert.notEqual(result.status, 0);
    assert.match(result.stderr, /API_SERVER_KEY is required/);
    assert.equal(fs.existsSync(path.join(root, '.env')), false);
  }
});

test('setup preserves supplied credentials and is idempotent', (t) => {
  const key = 'test-value-with-&-and-#-and-\\';
  const database = 'test-database-with-&-and-#-and-\\';
  const { root, hermesEnv, result } = runSetup(t, {
    key, database, existingDatabase: 'previous-test-value',
    existingHermesSettings: 'API_SERVER_HOST=0.0.0.0\n',
  });
  assert.equal(result.status, 0, result.stderr);
  const env = fs.readFileSync(path.join(root, '.env'), 'utf8');
  assert.equal(env, `DB_PASSWORD=${database}\nHERMES_API_KEY=${key}\n`);
  assert.match(fs.readFileSync(hermesEnv, 'utf8'), /^API_SERVER_ENABLED=true$/m);
  assert.match(fs.readFileSync(hermesEnv, 'utf8'), /^API_SERVER_HOST=127\.0\.0\.1$/m);
  assert.equal(fs.readFileSync(hermesEnv, 'utf8').split('\n')[0], `API_SERVER_KEY=${key}`);
});

test('setup reuses the database password already in the demo environment', (t) => {
  const { root, result } = runSetup(t, {
    key: 'operator-provided-test-value', existingDatabase: 'existing-test-value',
  });
  assert.equal(result.status, 0, result.stderr);
  assert.match(fs.readFileSync(path.join(root, '.env'), 'utf8'), /^DB_PASSWORD=existing-test-value$/m);
});

test('setup migrates old bridge-host URLs without changing ports or unrelated settings', (t) => {
  const { root, result } = runSetup(t, {
    key: 'operator-provided-test-value',
    database: 'test-database-value',
    existingSettings: [
      'DB_HOST=host.docker.internal',
      'HERMES_GATEWAY_URL=http://host.docker.internal:3001',
      'VOICE_GATEWAY_URL=http://host.docker.internal:8095',
      'SNAPSHOT_BASE_URL=http://host.docker.internal:8188',
      'VISION_MODEL_URL=http://host.docker.internal:8005/v1/chat/completions',
      'UNRELATED_URL=http://host.docker.internal:9000',
      '',
    ].join('\n'),
  });
  assert.equal(result.status, 0, result.stderr);
  const env = fs.readFileSync(path.join(root, '.env'), 'utf8');
  assert.match(env, /^DB_HOST=127\.0\.0\.1$/m);
  assert.match(env, /^HERMES_GATEWAY_URL=http:\/\/127\.0\.0\.1:3001$/m);
  assert.match(env, /^VOICE_GATEWAY_URL=http:\/\/127\.0\.0\.1:8095$/m);
  assert.match(env, /^SNAPSHOT_BASE_URL=http:\/\/127\.0\.0\.1:8188$/m);
  assert.match(env, /^VISION_MODEL_URL=http:\/\/127\.0\.0\.1:8005\/v1\/chat\/completions$/m);
  assert.match(env, /^UNRELATED_URL=http:\/\/host\.docker\.internal:9000$/m);
});

test('loopback reuse check rejects old network modes and wildcard publications', () => {
  for (const [mode, binding, expected] of [
    ['bridge', '127.0.0.1', 1],
    ['host', '0.0.0.0', 1],
    ['host', '::', 1],
    ['host', '', 1],
    ['host', '127.0.0.1\n0.0.0.0', 1],
    ['host', '127.0.0.1', 0],
  ]) {
    const result = spawnSync('bash', ['-c', `
      source "$STACK_SCRIPT"
      docker() {
        case "$3" in
          *NetworkMode*) printf '%s\\n' "$TEST_MODE" ;;
          *PortBindings*) printf '%s\\n' "$TEST_BINDING" ;;
          *) return 2 ;;
        esac
      }
      demo_loopback_configured
    `], {
      encoding: 'utf8',
      env: { ...process.env, STACK_SCRIPT: stackScript, TEST_MODE: mode, TEST_BINDING: binding },
    });
    assert.equal(result.status, expected, result.stderr);
  }
});

test('standalone sync preserves the operator key without seeding inference credentials', (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'edgemart-sync-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const hermesEnv = path.join(root, 'hermes.env');
  const demoEnv = path.join(root, 'demo.env');
  const key = 'test-operator-value-with-&-and-#';
  fs.writeFileSync(hermesEnv, `API_SERVER_KEY=${key}\n`);
  fs.writeFileSync(demoEnv, 'HERMES_API_KEY=previous-test-value\n');
  fs.writeFileSync(path.join(root, 'hermes'), `#!/bin/sh
case "$*" in
  "config get model.default") echo test-model ;;
  "config get model.base_url") echo http://localhost:8000/v1 ;;
  *) exit 1 ;;
esac
`, { mode: 0o700 });
  const result = spawnSync('bash', [path.join(demoRoot, 'scripts/sync-hermes-api-key.sh')], {
    encoding: 'utf8',
    env: {
      ...process.env, HERMES_ENV: hermesEnv, DEMO_ENV: demoEnv,
      PATH: `${root}:${process.env.PATH}`,
    },
  });
  assert.equal(result.status, 0, result.stderr);
  const env = fs.readFileSync(demoEnv, 'utf8');
  assert.ok(env.includes(`HERMES_API_KEY=${key}\n`));
  assert.match(env, /^VISION_MODEL_URL=http:\/\/127\.0\.0\.1:8000\/v1\/chat\/completions$/m);
  assert.match(env, /^VISION_MODEL_NAME=test-model$/m);
  assert.doesNotMatch(env, /VISION_API_KEY=/);
});

test('backend and MCP entry points reject missing credentials explicitly', () => {
  for (const [filename, expected] of [
    ['db.js', /DB_PASSWORD is required/],
    ['mcp-server.js', /DB_PASSWORD is required/],
    ['routes/chat.js', /HERMES_API_KEY is required/],
  ]) {
    const source = fs.readFileSync(path.join(demoRoot, 'backend/src', filename), 'utf8');
    assert.throws(() => vm.runInNewContext(source, {
      require: (name) => {
        if (name === 'path' || name === 'fs') return require(name);
        return { Router: () => ({}), config: () => ({}) };
      },
      __dirname: path.join(demoRoot, 'backend/src'),
      process: { env: {} },
    }), expected);
  }
});

test('backend listens only on IPv4 loopback', async (t) => {
  let server;
  const app = {
    use() {},
    get() {},
    listen(port, host, callback) {
      server = http.createServer((req, res) => res.end('ok'));
      return server.listen(port, host, callback);
    },
  };
  const express = Object.assign(() => app, { json() {} });
  const source = fs.readFileSync(path.join(demoRoot, 'backend/src/server.js'), 'utf8');
  vm.runInNewContext(source, {
    require(name) {
      if (name === 'express') return express;
      if (name === 'dotenv') return { config() {} };
      return () => ({});
    },
    process: { env: { PORT: '0' } },
    console: { log() {} },
    module: { exports: {} },
  });
  t.after(() => new Promise((resolve) => server.close(resolve)));
  await new Promise((resolve) => server.once('listening', resolve));
  assert.equal(server.address().address, '127.0.0.1');
  assert.equal(server.address().family, 'IPv4');
  const response = await fetch(`http://127.0.0.1:${server.address().port}`);
  assert.equal(await response.text(), 'ok');
  server.closeAllConnections();
});

test('Compose and Nginx keep demo services inside the host boundary', () => {
  const compose = fs.readFileSync(path.join(demoRoot, 'docker-compose.yml'), 'utf8');
  assert.equal((compose.match(/^\s+network_mode: host$/gm) || []).length, 2);
  const publications = [...compose.matchAll(/^\s+- "([^"]+:\d+)"$/gm)].map((match) => match[1]);
  assert.equal(publications.length, 3);
  for (const publication of publications) assert.ok(publication.startsWith('127.0.0.1:'));
  assert.doesNotMatch(compose, /host\.docker\.internal/);
  const nginx = fs.readFileSync(path.join(demoRoot, 'frontend/nginx.conf'), 'utf8');
  assert.match(nginx, /listen 127\.0\.0\.1:\$\{FRONTEND_HOST_PORT\};/);
  assert.match(nginx, /proxy_pass http:\/\/127\.0\.0\.1:3000;/);
  const dockerfile = fs.readFileSync(path.join(demoRoot, 'frontend/Dockerfile'), 'utf8');
  assert.match(dockerfile, /COPY nginx\.conf \/etc\/nginx\/templates\/default\.conf\.template/);
});

test('inference launchers publish on loopback and reject Podman host networking', () => {
  for (const name of ['start.sh', 'start-ovms.sh', 'start-llamacpp.sh']) {
    const source = fs.readFileSync(path.join(demoRoot, '../02-local-inferencing', name), 'utf8');
    assert.match(source, /-p "127\.0\.0\.1:\$\{HOST_PORT\}:/);
  }
  const result = spawnSync('bash', ['-c', `
    source "$INFERENCE_COMMON"
    mock_engine() { echo podman; }
    resolve_docker_network_opts
  `], {
    encoding: 'utf8',
    env: {
      ...process.env, DOCKER_BIN: 'mock_engine', VLLM_PODMAN_NETWORK: 'host',
      INFERENCE_COMMON: path.join(demoRoot, '../02-local-inferencing/vllm-common.sh'),
    },
  });
  assert.equal(result.status, 1, result.stderr);
  assert.match(result.stderr, /bypasses loopback-only port publishing/);
});

test('vision fetches snapshots over HTTP and sends no inference credentials', async (t) => {
  const requests = [];
  const server = http.createServer((req, res) => {
    let body = '';
    req.on('data', (chunk) => { body += chunk; });
    req.on('end', () => {
      requests.push({ url: req.url, headers: req.headers, body });
      if (req.url === '/snapshot.png') {
        res.setHeader('Content-Type', 'image/png');
        res.end('test-image');
      } else if (req.url === '/v1/models') {
        res.end(JSON.stringify({ data: [{ id: 'test-vision-model' }] }));
      } else if (req.url === '/v1/chat/completions') {
        res.end(JSON.stringify({
          choices: [{
            message: { content: '{"status":"clean","description":"Empty table."}' },
            finish_reason: 'stop',
          }],
        }));
      } else {
        res.writeHead(404).end();
      }
    });
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  t.after(() => new Promise((resolve) => {
    server.close(resolve);
    server.closeAllConnections();
  }));
  const base = `http://127.0.0.1:${server.address().port}`;
  const previousEnv = { ...process.env };
  process.env.SNAPSHOT_BASE_URL = base;
  process.env.VISION_MODEL_URL = `${base}/v1/chat/completions`;
  process.env.VISION_API_KEY = 'ignored-test-value';
  t.after(() => { process.env = previousEnv; });
  const { analyzeTableImage } = require('../src/services/vision-analysis');

  const result = await analyzeTableImage('/snapshot.png');
  assert.deepEqual(result, { status: 'clean', description: 'Empty table.' });
  assert.deepEqual(requests.map((r) => r.url), [
    '/snapshot.png', '/v1/models', '/v1/chat/completions',
  ]);
  for (const request of requests) assert.equal(request.headers.authorization, undefined);
  const payload = JSON.parse(requests[2].body);
  assert.equal(payload.model, 'test-vision-model');
  assert.equal(payload.messages[0].content[1].image_url.url,
    `data:image/png;base64,${Buffer.from('test-image').toString('base64')}`);
  await analyzeTableImage('/snapshot.png');
  assert.equal(requests.length, 3);
  await assert.rejects(analyzeTableImage('https://localhost/snapshot.png'), /must use http/);
});
