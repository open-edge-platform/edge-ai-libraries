/**
 * SPDX-FileCopyrightText: (C) 2026 Intel Corporation
 * SPDX-License-Identifier: Apache-2.0
 *
 * Fetch wrapper for the installer UI server: one function per endpoint, so components never call fetch directly.
 */
'use strict';

const ApiService = (function () {
  async function request(path, body) {
    const init = body === undefined ? {} : {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    };
    const response = await fetch(path, init);
    if (!response.ok) {
      let message = response.statusText;
      try { message = (await response.json()).error || message; } catch (_) { /* not JSON */ }
      throw new Error(message);
    }
    return response;
  }

  const json = async (path, body) => (await request(path, body)).json();

  return {
    schema: () => json('/api/schema'),
    preview: (base) => json('/api/preview', { base }),
    parse: (payload) => json('/api/parse', payload),
    preflight: () => json('/api/preflight'),
    deployment: (stateDirname, shimDir) => json(
      `/api/deployment?state_dirname=${encodeURIComponent(stateDirname || '')}&shim_dir=${encodeURIComponent(shimDir || '')}`),
    currentRun: () => json('/api/runs/current'),
    startRun: (action, base, options) => json('/api/run', { action, base, options }),
    stopRun: (id) => request(`/api/runs/${id}/stop`, {}),
    exportProfiles: async (base) => (await request('/api/export', { base, hosts: {} })).blob(),
    shutdown: () => request('/api/shutdown', {}),
  };
})();
