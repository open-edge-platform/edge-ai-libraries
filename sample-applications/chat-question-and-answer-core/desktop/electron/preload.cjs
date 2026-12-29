// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

// Bridge for the splash page only. The ChatQnA UI itself talks HTTP to the
// embedded server and gets no Node access.

const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('chatqnaDesktop', {
  onStatus: (callback) => {
    const listener = (_event, status) => callback(status);
    ipcRenderer.on('status', listener);
    return () => ipcRenderer.removeListener('status', listener);
  },
  retry: () => ipcRenderer.send('retry'),
  openLogs: () => ipcRenderer.send('open-logs'),
  openDataFolder: () => ipcRenderer.send('open-data-folder'),
  quit: () => ipcRenderer.send('quit'),
  // network.html
  network: {
    onInit: (callback) => ipcRenderer.on('network:init', (_event, data) => callback(data)),
    test: (setting) => ipcRenderer.invoke('network:test', setting),
    save: (setting) => ipcRenderer.send('network:save', setting),
    skip: () => ipcRenderer.send('network:skip'),
    cancel: () => ipcRenderer.send('network:cancel'),
  },
});
