/**
 * SPDX-FileCopyrightText: (C) 2026 Intel Corporation
 * SPDX-License-Identifier: Apache-2.0
 *
 * Loads a profile (pasted text, a .profile file or the exported .zip) into the form.
 */
'use strict';

const ProfileImport = (function () {
  const { $ } = Dom;
  const state = AppState.data;
  let onLoaded = () => {};

  const withValues = (values) => Object.fromEntries(Object.entries(values).filter(([, value]) => value !== ''));

  async function importText() {
    $('import-error').textContent = '';
    $('import-note').textContent = '';
    if (!$('import-text').value.trim()) {
      $('import-error').textContent = 'Paste a profile or choose a file first.';
      return;
    }
    try {
      const { values } = await ApiService.parse({ text: $('import-text').value });
      state.base = withValues(values);
      onLoaded();
      $('import-note').textContent = Object.keys(state.base).length
        ? 'Loaded the pasted profile into the form.'
        : 'The pasted profile sets nothing, so the form is back to the installer defaults.';
    } catch (error) {
      $('import-error').textContent = error.message;
    }
  }

  async function importZip(file) {
    const bytes = new Uint8Array(await file.arrayBuffer());
    let binary = '';
    for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
    const { base, hosts } = await ApiService.parse({ zip: btoa(binary) });
    state.base = withValues(base);
    onLoaded();
    $('import-text').value = '';
    const skipped = Object.keys(hosts || {}).length;
    $('import-note').textContent = (Object.keys(state.base).length
      ? `Loaded base.profile from ${file.name}.`
      : `base.profile in ${file.name} sets nothing, so the form is back to the installer defaults.`)
      + (skipped ? ` Ignored ${skipped} host file(s); the UI edits the base profile only.` : '');
  }

  async function importFile(file) {
    $('import-error').textContent = '';
    $('import-note').textContent = '';
    try {
      if (/\.zip$/i.test(file.name)) { await importZip(file); return; }
      const text = await file.text();
      if (/[\u0000\ufffd]/.test(text)) throw new Error('That is not a text profile. Choose a .profile file or the exported .zip.');
      $('import-text').value = text;
    } catch (error) {
      $('import-error').textContent = error.message;
    }
  }

  function init(handlers) {
    onLoaded = handlers.onLoaded;
    $('import-apply').addEventListener('click', importText);
    $('import-file').addEventListener('change', async (event) => {
      const file = event.target.files[0];
      if (file) await importFile(file);
      event.target.value = '';
    });
  }

  return { init };
})();
