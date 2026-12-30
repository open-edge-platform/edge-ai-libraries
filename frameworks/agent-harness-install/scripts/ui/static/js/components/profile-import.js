/**
 * SPDX-FileCopyrightText: (C) 2026 Intel Corporation
 * SPDX-License-Identifier: Apache-2.0
 *
 * Loads a profile (a .profile file or the exported .zip) into the form.
 */
'use strict';

const ProfileImport = (function () {
  const { $ } = Dom;
  const state = AppState.data;
  let onLoaded = () => {};

  const withValues = (values) => Object.fromEntries(Object.entries(values).filter(([, value]) => value !== ''));

  function applyBase(base, name, hosts) {
    state.base = withValues(base);
    onLoaded();
    const skipped = Object.keys(hosts || {}).length;
    $('import-note').textContent = (Object.keys(state.base).length
      ? `Loaded the settings from ${name}.`
      : `${name} sets nothing, so the form is back to the installer defaults.`)
      + (skipped ? ` Ignored ${skipped} host file(s); the UI edits the base profile only.` : '');
  }

  async function importZip(file) {
    const bytes = new Uint8Array(await file.arrayBuffer());
    let binary = '';
    for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
    const { base, hosts } = await ApiService.parse({ zip: btoa(binary) });
    applyBase(base, file.name, hosts);
  }

  async function importProfile(file) {
    const text = await file.text();
    if (/[\u0000\ufffd]/.test(text)) throw new Error('That is not a text profile. Choose a .profile file or the exported .zip.');
    const { values } = await ApiService.parse({ text });
    applyBase(values, file.name);
  }

  // The server refuses request bodies over 256 KiB by dropping the connection, which the browser reports only as "Failed to fetch".
  const MAX_FILE_BYTES = 128 * 1024;

  async function importFile(file) {
    $('import-error').textContent = '';
    $('import-note').textContent = '';
    try {
      if (file.size > MAX_FILE_BYTES) throw new Error('That file is too large to be a profile (the limit is 128 KB).');
      await (/\.zip$/i.test(file.name) ? importZip(file) : importProfile(file));
    } catch (error) {
      $('import-error').textContent = error.message;
    }
  }

  function init(handlers) {
    onLoaded = handlers.onLoaded;
    $('import-toggle').addEventListener('click', () => {
      const panel = $('import');
      panel.hidden = !panel.hidden;
      $('import-toggle').setAttribute('aria-expanded', String(!panel.hidden));
    });
    $('import-file').addEventListener('change', async (event) => {
      const file = event.target.files[0];
      if (file) await importFile(file);
      event.target.value = '';
    });
  }

  return { init };
})();
