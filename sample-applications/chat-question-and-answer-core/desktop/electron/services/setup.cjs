// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

// First-run / repair setup: makes sure a Python environment that can run the
// backend exists under the user data folder.
//
//   1. Find Python 3.11/3.12 (py launcher, PATH, per-user install folder).
//      If none, install Python 3.12 per-user with winget.
//   2. Create <userdata>\venv with it (recreated when broken).
//   3. pip install the requirements exported from uv.lock, skipped when the
//      file's hash matches the last successful install.
//   4. Seed <userdata>\model_config\default_model.yaml from the bundled template.
//
// Follows the Smart Classroom setup-runner approach, reduced to the one service
// this app has. Every step reports through `emit({ phase, message, line })`.

const crypto = require('crypto');
const fs = require('fs');
const path = require('path');

const paths = require('./paths.cjs');
const proc = require('./win-proc.cjs');
const proxy = require('./proxy.cjs');

// pyproject.toml: requires-python = ">=3.11,<3.13"
const SUPPORTED_MINORS = [12, 11];
const PREFERRED = [3, 12];
const PYTHON_WINGET_ID = `Python.Python.${PREFERRED.join('.')}`;
const TORCH_CPU_INDEX = 'https://download.pytorch.org/whl/cpu';
// Distributions whose installed metadata proves the environment is complete.
// Checked with importlib.metadata, which reads dist-info only and takes well
// under a second even on a cold disk cache.
const KEY_DISTRIBUTIONS = [
  'uvicorn', 'fastapi', 'openvino', 'openvino-genai', 'optimum-intel', 'langchain-huggingface', 'faiss-cpu', 'torch',
];
const METADATA_PROBE = `import importlib.metadata as m; [m.version(d) for d in ${JSON.stringify(KEY_DISTRIBUTIONS)}]`;
// Full import, run once after an install to prove the wheels actually load.
// Importing torch and OpenVINO cold can take minutes when on-access antivirus
// scanning inspects the freshly written DLLs, hence the generous timeout.
const IMPORT_PROBE = 'import uvicorn, fastapi, openvino, openvino_genai, optimum.intel, langchain_huggingface, faiss';
const IMPORT_PROBE_TIMEOUT_MS = 10 * 60 * 1000;

class SetupError extends Error {
  constructor(message, hint) {
    super(message);
    this.hint = hint;
  }
}

function sha256File(file) {
  return crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
}

function readText(file) {
  try { return fs.readFileSync(file, 'utf8').trim(); } catch { return null; }
}

// --- Python discovery -------------------------------------------------------

async function pythonCandidates() {
  const found = [];
  const launcher = await proc.run('py.exe', ['-0p']);
  if (launcher.ok) {
    for (const line of launcher.stdout.split(/\r?\n/)) {
      const match = line.match(/(\S:\\[^\r\n]*python\.exe)/i);
      if (match) found.push(match[1]);
    }
  }
  const where = await proc.run('where.exe', ['python']);
  if (where.ok) {
    for (const line of where.stdout.split(/\r?\n/)) {
      // The Microsoft Store alias is a stub that opens the Store instead of running.
      if (line.trim() && !line.includes('WindowsApps')) found.push(line.trim());
    }
  }
  // A per-user install made moments ago by winget is not yet on this process's
  // PATH and may not be registered with the launcher, so look there directly.
  if (process.env.LOCALAPPDATA) {
    for (const minor of SUPPORTED_MINORS) {
      const exe = path.join(process.env.LOCALAPPDATA, 'Programs', 'Python', `Python3${minor}`, 'python.exe');
      if (fs.existsSync(exe)) found.push(exe);
    }
  }
  return [...new Set(found.map((exe) => path.normalize(exe)))];
}

async function pythonVersion(exe) {
  const result = await proc.run(exe, ['-c', 'import sys;print("%d.%d.%d" % sys.version_info[:3])']);
  return result.ok && /^\d+\.\d+\.\d+$/.test(result.stdout) ? result.stdout : null;
}

async function findPython() {
  const usable = [];
  for (const exe of await pythonCandidates()) {
    const version = await pythonVersion(exe);
    if (!version) continue;
    const [major, minor] = version.split('.').map(Number);
    if (major === 3 && SUPPORTED_MINORS.includes(minor)) usable.push({ exe, version, minor });
  }
  usable.sort((a, b) => SUPPORTED_MINORS.indexOf(a.minor) - SUPPORTED_MINORS.indexOf(b.minor));
  return usable[0] ?? null;
}

async function installPythonWithWinget(emit) {
  const winget = await proc.run('where.exe', ['winget']);
  if (!winget.ok) {
    throw new SetupError(
      `Python ${PREFERRED.join('.')} is not installed and winget is not available.`,
      `Install Python ${PREFERRED.join('.')} from https://www.python.org/downloads/windows/ (per-user install is enough), then start the app again.`,
    );
  }
  emit({ phase: 'python', message: `Installing Python ${PREFERRED.join('.')} with winget (per-user)…` });
  const code = await proc.stream(
    'winget.exe',
    [
      'install', '-e', '--id', PYTHON_WINGET_ID, '--source', 'winget', '--scope', 'user',
      '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity',
    ],
    { env: proxy.childEnv(), onLine: (line) => emit({ phase: 'python', line }) },
  );
  if (code !== 0) {
    throw new SetupError(
      `winget could not install Python ${PREFERRED.join('.')} (exit code ${code}).`,
      `Run "winget install -e --id ${PYTHON_WINGET_ID} --scope user" in a terminal, or install it from python.org, then start the app again.`,
    );
  }
}

// --- Virtual environment ----------------------------------------------------

async function venvHealthy() {
  const python = paths.venvPython();
  if (!fs.existsSync(python)) return false;
  return (await pythonVersion(python)) !== null;
}

async function ensureVenv(emit, interpreter) {
  const dir = paths.venvDir();
  if (await venvHealthy()) {
    emit({ phase: 'venv', message: `Python environment found (${dir})` });
    return;
  }
  if (fs.existsSync(dir)) {
    emit({ phase: 'venv', message: 'Existing Python environment is broken; recreating it…' });
    fs.rmSync(dir, { recursive: true, force: true });
    // A stale stamp must not skip the dependency install into the new venv.
    fs.rmSync(paths.requirementsStamp(), { force: true });
  }
  emit({ phase: 'venv', message: `Creating Python environment with ${interpreter.exe} (${interpreter.version})…` });
  const code = await proc.stream(interpreter.exe, ['-m', 'venv', dir], { onLine: (line) => emit({ phase: 'venv', line }) });
  if (code !== 0 || !(await venvHealthy())) {
    throw new SetupError(`Could not create the Python environment in ${dir} (exit code ${code}).`);
  }
  fs.writeFileSync(paths.venvStamp(), JSON.stringify({ interpreter: interpreter.exe, version: interpreter.version, created: new Date().toISOString() }, null, 2));
}

// --- Dependencies -----------------------------------------------------------

function pipEnv() {
  return {
    ...proxy.childEnv(),
    PIP_CACHE_DIR: paths.pipCacheDir(),
    PIP_DISABLE_PIP_VERSION_CHECK: '1',
    PYTHONUTF8: '1',
  };
}

const lastLine = (text, fallback) => text.split(/\r?\n/).filter(Boolean).pop() || fallback;

/** Cheap check: are the key distributions installed? Resolves to null or a failure reason. */
async function metadataProbe(python) {
  const result = await proc.run(python, ['-c', METADATA_PROBE], { timeout: 60000, env: pipEnv() });
  return result.ok ? null : lastLine(result.stderr, 'metadata check failed');
}

/** Full import check, used once after an install. Resolves to null or a failure reason. */
async function importProbe(python) {
  const result = await proc.run(python, ['-c', IMPORT_PROBE], { timeout: IMPORT_PROBE_TIMEOUT_MS, env: pipEnv() });
  if (result.ok) return null;
  if (result.code === null && result.signal) return `import did not finish within ${IMPORT_PROBE_TIMEOUT_MS / 60000} minutes`;
  return lastLine(result.stderr, 'import failed');
}

async function ensureDependencies(emit) {
  const requirements = paths.requirementsFile();
  if (!fs.existsSync(requirements)) {
    throw new SetupError(
      `Requirements file not found: ${requirements}`,
      paths.isPackaged() ? 'The installation is incomplete; reinstall the app.' : 'Run "npm run export-requirements" in desktop/ first.',
    );
  }
  const python = paths.venvPython();
  const wanted = sha256File(requirements);
  const stamp = paths.requirementsStamp();

  if (readText(stamp) === wanted) {
    emit({ phase: 'deps', message: 'Checking Python dependencies…' });
    const failure = await metadataProbe(python);
    if (!failure) {
      emit({ phase: 'deps', message: 'Python dependencies are up to date' });
      return;
    }
    emit({ phase: 'deps', message: `Dependency check failed (${failure}); reinstalling…` });
  }

  emit({ phase: 'deps', message: 'Installing Python dependencies (about 1.5 GB, a few minutes)…' });
  const code = await proc.stream(
    python,
    [
      '-m', 'pip', 'install', '--progress-bar', 'off', '--prefer-binary',
      '-r', requirements, '--extra-index-url', TORCH_CPU_INDEX,
    ],
    { cwd: paths.backendHome(), env: pipEnv(), onLine: (line) => emit({ phase: 'deps', line }) },
  );
  if (code !== 0) {
    throw new SetupError(
      `pip install failed (exit code ${code}).`,
      'Check the network connection and proxy settings (HTTP_PROXY/HTTPS_PROXY), then choose Retry.',
    );
  }
  emit({
    phase: 'deps',
    message: 'Verifying the installed packages load…',
    hint: 'Loading PyTorch and OpenVINO for the first time can take a few minutes while Windows scans the new files.',
  });
  const failure = await importProbe(python);
  if (failure) throw new SetupError(`Dependencies installed but the environment does not import cleanly: ${failure}`);
  fs.writeFileSync(stamp, wanted);
  emit({ phase: 'deps', message: 'Python dependencies installed', hint: '' });
}

// --- Configuration ----------------------------------------------------------

function ensureModelConfig(emit) {
  const target = paths.defaultModelConfig();
  if (fs.existsSync(target)) return;
  const template = paths.bundledModelConfigTemplate();
  if (!fs.existsSync(template)) throw new SetupError(`Model configuration template not found: ${template}`);
  fs.copyFileSync(template, target);
  emit({ phase: 'config', message: `Default model configuration written to ${target}` });
}

// --- Entry point ------------------------------------------------------------

/**
 * Runs every setup step. Resolves with the venv interpreter to start the
 * backend with; rejects with a SetupError (message + optional hint).
 */
async function runSetup(emit) {
  paths.ensureUserData();

  emit({ phase: 'python', message: 'Looking for Python 3.12 / 3.11…' });
  let python = await findPython();
  if (!python) {
    await installPythonWithWinget(emit);
    python = await findPython();
    if (!python) {
      throw new SetupError(
        'Python was installed but could not be found.',
        'Restart the app. If the problem persists, sign out and in again so the new PATH is picked up.',
      );
    }
  }
  emit({ phase: 'python', message: `Using Python ${python.version} (${python.exe})` });

  await ensureVenv(emit, python);
  await ensureDependencies(emit);
  ensureModelConfig(emit);

  return { python: paths.venvPython() };
}

module.exports = { runSetup, SetupError, findPython };
