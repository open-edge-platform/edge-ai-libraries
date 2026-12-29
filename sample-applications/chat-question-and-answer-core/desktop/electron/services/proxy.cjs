// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

// Network settings for the child processes (winget, pip, the backend's model
// downloads). Start-menu launches do not inherit variables set in a terminal,
// so a proxy entered once is kept in <userdata>\proxy.json and applied to every
// child. Precedence: saved setting > HTTP(S)_PROXY in the environment > none.
//
// Also owns the variables that keep the Python stack from phoning home:
// openvino-telemetry posts events at interpreter exit and, without a working
// proxy, stalls every Python process for one TCP timeout per attempt
// (measured: 16 s to 2 min). The opt-out removes that regardless of network.

const fs = require('fs');
const paths = require('./paths.cjs');
const proc = require('./win-proc.cjs');

// Everything a first run downloads from: pip index, PyTorch CPU wheels, model hub.
const PROBE_URLS = [
  'https://pypi.org/simple/pip/',
  'https://download.pytorch.org/whl/cpu/',
  'https://huggingface.co/api/models/BAAI/bge-small-en-v1.5',
];
const PROBE_TIMEOUT_S = 6;
const DEFAULT_NO_PROXY = 'localhost,127.0.0.1';

const QUIET_ENV = {
  OPENVINO_TELEMETRY_OPTOUT: '1',
  HF_HUB_DISABLE_TELEMETRY: '1',
  DO_NOT_TRACK: '1',
};

const clean = (value) => (typeof value === 'string' ? value.trim() : '');

/** Normalised setting: { httpProxy, httpsProxy, noProxy }. */
function normalise(setting = {}) {
  return {
    httpProxy: clean(setting.httpProxy),
    httpsProxy: clean(setting.httpsProxy),
    noProxy: clean(setting.noProxy) || DEFAULT_NO_PROXY,
  };
}

const hasProxy = (setting) => !!(setting.httpProxy || setting.httpsProxy);

function load() {
  try {
    const data = JSON.parse(fs.readFileSync(paths.proxyConfigFile(), 'utf8'));
    // `url` is the single-field format of earlier builds.
    const legacy = clean(data.url);
    return { ...normalise({ httpProxy: data.httpProxy ?? legacy, httpsProxy: data.httpsProxy ?? legacy, noProxy: data.noProxy }), decided: !!data.decided };
  } catch {
    return null;
  }
}

function save(setting) {
  paths.ensureUserData();
  const data = { ...normalise(setting), decided: true, updated: new Date().toISOString() };
  fs.writeFileSync(paths.proxyConfigFile(), JSON.stringify(data, null, 2));
  return data;
}

/** Proxy inherited from the launching environment, if any. */
function fromEnvironment() {
  const env = process.env;
  const setting = normalise({
    httpProxy: env.HTTP_PROXY || env.http_proxy || '',
    httpsProxy: env.HTTPS_PROXY || env.https_proxy || '',
    noProxy: env.NO_PROXY || env.no_proxy || '',
  });
  return hasProxy(setting) ? setting : null;
}

/** Windows (WinINET) proxy setting, used to pre-fill the form. */
async function detectSystemProxy() {
  if (!proc.isWindows) return null;
  const key = 'HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings';
  const read = async (name) => {
    const result = await proc.run('reg.exe', ['query', key, '/v', name]);
    const match = result.ok && result.stdout.match(new RegExp(`${name}\\s+REG_\\w+\\s+(.+)$`, 'm'));
    return match ? match[1].trim() : '';
  };
  const enabled = (await read('ProxyEnable')).toLowerCase() === '0x1';
  const server = await read('ProxyServer');
  const pac = await read('AutoConfigURL');
  const detected = { httpProxy: '', httpsProxy: '', pac };
  if (enabled && server) {
    // "host:port" (all protocols) or "http=host:port;https=host:port;..."
    const withScheme = (value) => (value.includes('://') ? value : `http://${value}`);
    if (server.includes('=')) {
      for (const part of server.split(';').map((s) => s.trim())) {
        if (part.startsWith('http=')) detected.httpProxy = withScheme(part.slice(5));
        if (part.startsWith('https=')) detected.httpsProxy = withScheme(part.slice(6));
      }
      if (!detected.httpsProxy) detected.httpsProxy = detected.httpProxy;
    } else {
      detected.httpProxy = detected.httpsProxy = withScheme(server);
    }
  }
  return detected;
}

/** The setting in force: saved file first, then the launching environment. */
function current() {
  const saved = load();
  if (saved && hasProxy(saved)) return { ...saved, source: 'saved' };
  const env = fromEnvironment();
  if (env && !(saved && saved.decided)) return { ...env, decided: false, source: 'environment' };
  return { ...normalise(saved || {}), decided: !!saved?.decided, source: saved ? 'saved' : 'none' };
}

/** Short human-readable form for logs and status lines. */
function describe(setting) {
  if (!hasProxy(setting)) return 'direct';
  if (setting.httpProxy === setting.httpsProxy || !setting.httpProxy || !setting.httpsProxy) return setting.httpsProxy || setting.httpProxy;
  return `http ${setting.httpProxy}, https ${setting.httpsProxy}`;
}

/** Environment for every child process: proxy (if any) plus the quiet switches. */
function childEnv(setting = current()) {
  const env = { ...process.env, ...QUIET_ENV };
  for (const name of ['HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY', 'http_proxy', 'https_proxy', 'no_proxy']) delete env[name];
  const s = normalise(setting);
  if (s.httpProxy) env.HTTP_PROXY = env.http_proxy = s.httpProxy;
  if (s.httpsProxy) env.HTTPS_PROXY = env.https_proxy = s.httpsProxy;
  if (hasProxy(s)) env.NO_PROXY = env.no_proxy = s.noProxy;
  return env;
}

/**
 * Can the package index, the wheel index and the model hub be reached with `setting`?
 * Uses curl.exe (present on Windows 10 1803+) with the same HTTP(S)_PROXY/NO_PROXY
 * environment the children get, so the test matches what pip and huggingface_hub see.
 * Resolves { ok, results: [{url, status, error}] }.
 */
async function probe(setting = current()) {
  const env = childEnv(setting);
  const results = await Promise.all(PROBE_URLS.map(async (url) => {
    const args = ['-sS', '-o', proc.isWindows ? 'NUL' : '/dev/null', '-w', '%{http_code}', '--max-time', String(PROBE_TIMEOUT_S), '-I'];
    if (!hasProxy(normalise(setting))) args.push('--noproxy', '*');
    args.push(url);
    const result = await proc.run('curl.exe', args, { timeout: (PROBE_TIMEOUT_S + 4) * 1000, env });
    const status = Number(result.stdout.trim().slice(-3)) || 0;
    return { url, status, error: result.ok ? '' : (result.stderr.split(/\r?\n/).filter(Boolean).pop() || 'unreachable') };
  }));
  return { ok: results.every((r) => r.status >= 200 && r.status < 500), results };
}

module.exports = { load, save, current, describe, hasProxy, normalise, childEnv, probe, detectSystemProxy, fromEnvironment, QUIET_ENV };
