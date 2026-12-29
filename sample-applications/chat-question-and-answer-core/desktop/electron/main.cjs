// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

// Electron main process for the Chat Q&A Core desktop app.
//
// Start-up: a splash page (splash.html) shows progress while
//   1. services/setup.cjs makes sure a Python environment exists,
//   2. services/backend.cjs starts uvicorn on a free loopback port,
//   3. server.cjs serves the built UI and proxies /api to that port,
//   4. the backend reports healthy (first run: after model download/convert),
// then the window navigates to the UI. The UI is the unmodified vite build.

const fs = require('fs');
const path = require('path');
const { app, BrowserWindow, Menu, dialog, ipcMain, shell } = require('electron');

const paths = require('./services/paths.cjs');
const proc = require('./services/win-proc.cjs');
const proxy = require('./services/proxy.cjs');
const { runSetup, SetupError } = require('./services/setup.cjs');
const { Backend, HOST } = require('./services/backend.cjs');
const { startServer } = require('./server.cjs');

const backend = new Backend();
let server = null;
let win = null;
let bootstrapping = false;
let quitting = false;

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (win) {
      if (win.isMinimized()) win.restore();
      win.focus();
    }
  });
}

function send(status) {
  if (win && !win.isDestroyed()) win.webContents.send('status', status);
}

function appendSetupLog(text) {
  try {
    fs.appendFileSync(paths.setupLog(), `${new Date().toISOString()} ${text}\n`);
  } catch {
    // Logging must never break start-up.
  }
}

function emit(status) {
  if (status.message) appendSetupLog(`[${status.phase}] ${status.message}`);
  else if (status.line) appendSetupLog(`[${status.phase}] ${status.line}`);
  send(status);
}

// ---------------------------------------------------------------------------
// Network settings dialog (network.html), modal over the main window.
// Resolves with 'saved' | 'skipped' | 'cancelled'.
// ---------------------------------------------------------------------------
let networkDialog = null;

function showNetworkDialog({ settingsMode }) {
  if (networkDialog) {
    networkDialog.focus();
    return Promise.resolve('cancelled');
  }
  return new Promise((resolve) => {
    networkDialog = new BrowserWindow({
      parent: win || undefined,
      modal: !!win,
      width: 560,
      height: 560,
      resizable: false,
      minimizable: false,
      maximizable: false,
      title: 'Network settings',
      autoHideMenuBar: true,
      backgroundColor: '#f4f4f4',
      webPreferences: { preload: path.join(__dirname, 'preload.cjs'), contextIsolation: true, nodeIntegration: false, sandbox: true },
    });
    let outcome = 'cancelled';
    const finish = (result) => { outcome = result; networkDialog?.close(); };
    const onSave = (_event, setting) => { const saved = proxy.save(setting); appendSetupLog(`[network] proxy saved: ${proxy.describe(saved)}; no_proxy=${saved.noProxy}`); finish('saved'); };
    const onSkip = () => { proxy.save({}); appendSetupLog('[network] continuing without proxy'); finish('skipped'); };
    const onCancel = () => finish('cancelled');
    ipcMain.on('network:save', onSave);
    ipcMain.on('network:skip', onSkip);
    ipcMain.on('network:cancel', onCancel);
    networkDialog.on('closed', () => {
      ipcMain.removeListener('network:save', onSave);
      ipcMain.removeListener('network:skip', onSkip);
      ipcMain.removeListener('network:cancel', onCancel);
      networkDialog = null;
      resolve(outcome);
    });
    networkDialog.webContents.once('did-finish-load', async () => {
      const detected = await proxy.detectSystemProxy().catch(() => null);
      networkDialog?.webContents.send('network:init', { settingsMode, current: proxy.current(), detected });
    });
    networkDialog.loadFile(path.join(__dirname, 'network.html'));
  });
}

ipcMain.handle('network:test', (_event, setting) => proxy.probe(proxy.normalise(setting || {})));

/**
 * Make sure pip and the model hub are reachable before setup needs them.
 * Asks for a proxy once when they are not; a saved decision is not asked again.
 */
async function ensureConnectivity() {
  const setting = proxy.current();
  const viaProxy = proxy.hasProxy(setting);
  emit({ phase: 'network', message: viaProxy ? `Checking network through proxy (${proxy.describe(setting)})…` : 'Checking network…' });
  const result = await proxy.probe(setting);
  if (result.ok) {
    emit({ phase: 'network', message: viaProxy ? `Network OK via proxy (${setting.source})` : 'Network OK (direct)' });
    return;
  }
  const detail = result.results.map((r) => `${r.url}: ${r.status ? `HTTP ${r.status}` : (r.error || 'unreachable')}`).join('; ');
  appendSetupLog(`[network] probe failed: ${detail}`);
  if (setting.decided && setting.source === 'saved') {
    emit({ phase: 'network', message: 'Network unreachable; continuing with the saved setting', hint: 'Downloads will fail if they are needed. Change the proxy under Help → Network settings.' });
    return;
  }
  emit({ phase: 'network', message: 'Network unreachable; waiting for proxy settings…' });
  const outcome = await showNetworkDialog({ settingsMode: false });
  const after = proxy.current();
  emit({ phase: 'network', message: outcome === 'saved' && proxy.hasProxy(after) ? `Using proxy ${proxy.describe(after)}` : 'Continuing without proxy', hint: '' });
}

async function bootstrap() {
  if (bootstrapping) return;
  bootstrapping = true;
  try {
    paths.ensureUserData();
    send({ dataDir: paths.userDataDir() });
    appendSetupLog(`==== start (packaged=${paths.isPackaged()}, home=${paths.backendHome()}) ====`);

    const uiDist = paths.uiDist();
    if (!fs.existsSync(path.join(uiDist, 'index.html'))) {
      throw new SetupError(
        `The UI build was not found in ${uiDist}.`,
        paths.isPackaged() ? 'The installation is incomplete; reinstall the app.' : 'Run "npm run build:ui" in desktop/ first.',
      );
    }

    await ensureConnectivity();
    const { python } = await runSetup(emit);

    const port = await proc.freePort();
    emit({ phase: 'backend', message: `Starting the backend on port ${port}…`, hint: 'On the first start this downloads and converts the models (several GB); the log below shows the progress.' });
    backend.start({ python, port, onLine: (line) => send({ phase: 'backend', line }) });

    server = await startServer(uiDist, `http://${HOST}:${port}`);
    await backend.waitHealthy();

    emit({ phase: 'backend', state: 'done', message: 'Backend is ready', hint: '' });
    appendSetupLog(`ui at ${server.origin}, backend at http://${HOST}:${port}`);
    if (win && !win.isDestroyed()) await win.loadURL(`${server.origin}/`);
  } catch (error) {
    appendSetupLog(`FAILED: ${error.stack || error.message}`);
    await backend.stop();
    server?.close();
    server = null;
    send({
      phase: error.phase || 'backend',
      state: 'failed',
      message: error.message,
      hint: error instanceof SetupError ? error.hint : `See ${paths.backendLog()} for details.`,
    });
  } finally {
    bootstrapping = false;
  }
}

async function shutdown() {
  await backend.stop();
  server?.close();
  server = null;
}

function buildMenu() {
  const template = [
    { label: 'File', submenu: [{ role: 'quit' }] },
    { label: 'Edit', submenu: [{ role: 'undo' }, { role: 'redo' }, { type: 'separator' }, { role: 'cut' }, { role: 'copy' }, { role: 'paste' }, { role: 'selectAll' }] },
    { label: 'View', submenu: [{ role: 'reload' }, { role: 'toggleDevTools' }, { type: 'separator' }, { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' }, { type: 'separator' }, { role: 'togglefullscreen' }] },
    {
      label: 'Help',
      submenu: [
        {
          label: 'Network settings…',
          click: async () => {
            const outcome = await showNetworkDialog({ settingsMode: true });
            if (outcome === 'saved') {
              dialog.showMessageBox(win, {
                type: 'info',
                title: 'Network settings',
                message: 'Saved. The new proxy applies to downloads started from now on; restart the app if a download is in progress.',
              });
            }
          },
        },
        { type: 'separator' },
        { label: 'Open data folder', click: () => shell.openPath(paths.userDataDir()) },
        { label: 'Open log folder', click: () => shell.openPath(paths.logDir()) },
        { label: 'Open model configuration', click: () => shell.openPath(paths.defaultModelConfig()) },
        { type: 'separator' },
        {
          label: 'About',
          click: () => dialog.showMessageBox(win, {
            type: 'info',
            title: 'Chat Q&A Core',
            message: `Chat Q&A Core ${app.getVersion()}`,
            detail: `Backend: ${paths.backendHome()}\nData: ${paths.userDataDir()}\nElectron ${process.versions.electron}, Node ${process.versions.node}`,
          }),
        },
      ],
    },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

function createWindow() {
  win = new BrowserWindow({
    width: 1280,
    height: 860,
    minWidth: 900,
    minHeight: 600,
    title: 'Chat Q&A Core',
    backgroundColor: '#f4f4f4',
    icon: path.join(__dirname, '..', 'build', 'icon.png'),
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  win.on('page-title-updated', (event) => event.preventDefault());
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:/i.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  win.on('closed', () => { win = null; });
  win.loadFile(path.join(__dirname, 'splash.html'));
}

ipcMain.on('retry', () => { bootstrap(); });
ipcMain.on('open-logs', () => { paths.ensureUserData(); shell.openPath(paths.logDir()); });
ipcMain.on('open-data-folder', () => { paths.ensureUserData(); shell.openPath(paths.userDataDir()); });
ipcMain.on('quit', () => app.quit());

app.whenReady().then(() => {
  buildMenu();
  createWindow();
  win.webContents.once('did-finish-load', () => { bootstrap(); });
});

app.on('window-all-closed', () => app.quit());

app.on('before-quit', (event) => {
  if (quitting) return;
  quitting = true;
  event.preventDefault();
  shutdown().finally(() => app.quit());
});

// Last resort if Electron goes down without the quit sequence.
process.on('exit', () => backend.stopSync());
