/**
 * SPDX-FileCopyrightText: (C) 2026 Intel Corporation
 * SPDX-License-Identifier: Apache-2.0
 *
 * Wires the components together: live preview, action buttons, export, quit and start-up.
 */
'use strict';

(() => {
  const { $, el } = Dom;
  const state = AppState.data;

  const labels = (keys) => keys.map((key) => AppState.fieldOf(key).label).join(', ');

  function syncActions() {
    const blocked = AppState.needsModel() && state.missing.length > 0;
    // The observability setup only has to be consistent for an install and for an export.
    const installBlocked = AppState.needsModel() && !!state.installError;
    const running = RunPanel.isRunning();
    const unconfirmed = $('run-action').value === 'uninstall' && $('opt-confirm').value.trim() !== 'uninstall';
    $('run-action').disabled = running;
    $('run-start').disabled = running || blocked || installBlocked || unconfirmed || state.profileInvalid;
    $('run-blocked').textContent = blocked ? `Fill in the required settings (*) first: ${labels(state.missing)}.`
      : (installBlocked ? `An install is not possible with these settings: ${state.installError}` : '');
    $('export-zip').disabled = running || state.profileInvalid || state.missing.length > 0 || !!state.installError;
    for (const control of document.querySelectorAll('#form input, #form select, #import input, #import-toggle')) {
      control.disabled = running;
    }
    const openshell = (state.base.HARNESS_RUNTIME || 'host') === 'openshell';
    $('opt-sandbox-only').disabled = !openshell;
    $('opt-keep-data').disabled = openshell;
    Dom.setInfo($('uninstall-info'), 'Uninstall removes the deployment, its containers and state.'
      + (state.modelsDir ? ` Downloaded models in ${state.modelsDir} are ${$('opt-keep-models').checked ? 'kept' : 'deleted'}.` : ''));
    $('export-error').textContent = state.missing.length > 0
      ? `Fill in the required settings (*) first: ${labels(state.missing)}.` : (state.installError || '');
    if (state.preflight) Preflight.render();
  }

  // ----------------------------------------------------------- preview --
  function schedulePreview() {
    clearTimeout(state.previewTimer);
    syncActions();
    state.previewTimer = setTimeout(refreshPreview, 350);
  }

  async function refreshPreview() {
    const seq = ++state.previewSeq;
    let data;
    try {
      data = await ApiService.preview(AppState.payloadBase());
    } catch (error) {
      $('preview-status').textContent = `Preview failed: ${error.message}`;
      return;
    }
    if (seq !== state.previewSeq) return;
    const general = ConfigForm.showErrors(data.errors);
    const bad = Object.keys(data.errors).length > 0;
    const reason = (data.effective || '').split('\n').find((line) => line.trim());
    $('preview-status').textContent = bad
      ? `Fix the highlighted fields. ${general.join(' ')}`
      : (data.loader_ok ? (data.install_error || '')
        : data.loader_ok === null
          ? `Could not check these settings, because the installer check did not run.${reason ? ` ${reason.trim()}` : ''}`
          : `The installer rejected these settings.${reason ? ` ${reason.trim()}` : ''}`);
    $('preview-warnings').replaceChildren(...data.warnings.map((text) => el('li', { text })));
    $('preview-base').textContent = data.base_text;
    $('preview-settings').hidden = !data.base_text;
    state.profileInvalid = bad;
    state.installError = data.install_error || '';
    state.missing = data.missing;
    state.modelsDir = data.models_dir;
    ConfigForm.applyRequired(data);
    syncActions();
  }

  // The exported-model check reads this machine's disk, so re-read it after a run and on return to the tab.
  // The preflight runs `sudo -n true`, which renews cached sudo credentials, so only a finished run repeats it.
  function refreshMachineState(withPreflight) {
    if (withPreflight) Preflight.load().catch(() => {});
    else Preflight.refreshDeployment().catch(() => {});
    refreshPreview();
  }

  // ------------------------------------------------------------ export --
  async function exportZip() {
    $('export-error').textContent = '';
    try {
      const url = URL.createObjectURL(await ApiService.exportProfiles(AppState.payloadBase()));
      const link = el('a', { href: url, download: 'agent-harness-profiles.zip' });
      document.body.append(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (error) {
      $('export-error').textContent = error.message;
    }
  }

  async function quit() {
    if (!confirm('Stop the UI server? A run in progress is stopped too.')) return;
    try { await ApiService.shutdown(); } catch (_) { /* server already gone */ }
    document.body.replaceChildren(el('p', { class: 'stopped', text: 'The UI has stopped. You can close this tab.' }));
  }

  async function init() {
    Dom.initInfo();
    const toggle = $('themeToggle');
    ThemeManager.syncToggle(document.documentElement.getAttribute('data-theme'), toggle);
    toggle.addEventListener('click', () => ThemeManager.toggleTheme(toggle));

    state.schema = await ApiService.schema();
    ConfigForm.init({
      onEdit: (key) => {
        schedulePreview();
        if (key === 'HARNESS_STATE_DIRNAME') Preflight.refreshDeployment().catch(() => {});
      },
    });
    ProfileImport.init({ onLoaded: () => { ConfigForm.build(); schedulePreview(); } });
    RunPanel.init({ onChange: syncActions, onFinished: () => refreshMachineState(true) });
    Preflight.init();
    $('export-zip').addEventListener('click', exportZip);
    $('quit').addEventListener('click', quit);
    Preflight.load().catch(() => {});
    refreshPreview();
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible' && !RunPanel.isRunning()) refreshMachineState();
    });
    RunPanel.resume().catch(() => {});
  }

  init().catch((error) => { document.body.replaceChildren(el('p', { class: 'error', text: `Could not start the UI: ${error.message}` })); });
})();
