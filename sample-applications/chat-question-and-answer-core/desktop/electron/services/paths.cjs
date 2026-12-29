// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

// Every filesystem location the desktop app touches. Nothing else builds paths by hand.
//
// Two layouts are supported:
//   - packaged: <install>\resources\backend (source), <install>\resources\ui (vite build)
//   - checkout: desktop/ next to app/ and ui/ in chat-question-and-answer-core
// Run-time data always lives under %LOCALAPPDATA%\ChatQnACore (CHATQNA_USERDATA
// overrides it), so neither the install folder nor the checkout is written to.

const fs = require('fs');
const path = require('path');

// desktop/electron/services -> desktop/electron -> desktop -> chat-question-and-answer-core
const CHECKOUT_HOME = path.resolve(__dirname, '..', '..', '..');
const DESKTOP_DIR = path.resolve(__dirname, '..', '..');

const isWindows = process.platform === 'win32';

function isBackendHome(dir) {
  return !!dir && fs.existsSync(path.join(dir, 'app', 'server.py'));
}

function packagedResources() {
  return typeof process.resourcesPath === 'string' && isBackendHome(path.join(process.resourcesPath, 'backend'))
    ? process.resourcesPath
    : null;
}

const isPackaged = () => packagedResources() !== null;

function backendHome() {
  const override = process.env.CHATQNA_HOME;
  if (isBackendHome(override)) return path.resolve(override);
  const resources = packagedResources();
  return resources ? path.join(resources, 'backend') : CHECKOUT_HOME;
}

function uiDist() {
  const resources = packagedResources();
  return resources ? path.join(resources, 'ui') : path.join(CHECKOUT_HOME, 'ui', 'dist');
}

function requirementsFile() {
  const resources = packagedResources();
  return resources
    ? path.join(resources, 'backend', 'requirements.txt')
    : path.join(DESKTOP_DIR, 'build', 'requirements.txt');
}

function userDataDir() {
  const override = process.env.CHATQNA_USERDATA;
  if (override) return path.resolve(override);
  const base = process.env.LOCALAPPDATA || path.join(require('os').homedir(), 'AppData', 'Local');
  return path.join(base, 'ChatQnACore');
}

const under = (...parts) => path.join(userDataDir(), ...parts);

const paths = {
  isWindows,
  isPackaged,
  backendHome,
  uiDist,
  requirementsFile,
  userDataDir,
  bundledModelConfigTemplate: () => path.join(backendHome(), 'model_config', 'sample', 'openvino_template.yaml'),

  venvDir: () => under('venv'),
  venvPython: (dir = under('venv')) => (isWindows ? path.join(dir, 'Scripts', 'python.exe') : path.join(dir, 'bin', 'python')),
  pipCacheDir: () => under('pip-cache'),

  modelCacheDir: () => under('model_cache'),
  hfHome: () => under('huggingface'),
  documentsDir: () => under('documents'),
  indexDir: () => under('index'),
  modelConfigDir: () => under('model_config'),
  defaultModelConfig: () => under('model_config', 'default_model.yaml'),
  userModelConfig: () => under('model_config', 'config.yaml'),

  stateDir: () => under('state'),
  requirementsStamp: () => under('state', 'requirements.sha256'),
  venvStamp: () => under('state', 'venv.json'),
  proxyConfigFile: () => under('proxy.json'),
  logDir: () => under('logs'),
  backendLog: () => under('logs', 'backend.log'),
  setupLog: () => under('logs', 'setup.log'),

  ensureUserData() {
    for (const dir of [userDataDir(), this.stateDir(), this.logDir(), this.modelConfigDir(), this.documentsDir(), this.modelCacheDir()]) {
      fs.mkdirSync(dir, { recursive: true });
    }
  },
};

module.exports = paths;
