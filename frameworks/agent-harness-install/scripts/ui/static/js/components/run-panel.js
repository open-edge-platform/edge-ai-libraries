/**
 * SPDX-FileCopyrightText: (C) 2026 Intel Corporation
 * SPDX-License-Identifier: Apache-2.0
 *
 * The Run panel: action, Start/Stop, status, uninstall options and the streamed log.
 */
'use strict';

const RunPanel = (function () {
  const { $, el } = Dom;
  const state = AppState.data;
  const OUTCOME_STATUS = { succeeded: 'connected', failed: 'disconnected', stopped: 'disconnected' };
  let handlers = { onChange() {}, onFinished() {} };
  let stream = null;
  let starting = false; // true from the Start click until the run is attached or refused

  const isRunning = () => starting || !!(state.run && !state.run.done);

  function setRunning(running, label, outcome) {
    $('run-stop').disabled = !running;
    StatusDot.render($('run-status'), running ? 'connecting' : (OUTCOME_STATUS[outcome] || 'idle'), label);
    handlers.onChange();
  }

  function logClass(line) {
    if (/^\[(ERROR|FAIL)\]/.test(line)) return 'l-err';
    if (/^\[WARN/.test(line)) return 'l-warn';
    if (/^===|^\[\d+\/\d+\]/.test(line)) return 'l-head';
    if (/^\s*[\u2713\u2714]/.test(line)) return 'l-ok';
    if (/^\[INFO\]/.test(line)) return 'l-info';
    return '';
  }

  function appendLog(line) {
    const log = $('run-log');
    const atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
    const cls = logClass(line);
    log.append(cls ? el('span', { class: cls, text: `${line}\n` }) : document.createTextNode(`${line}\n`));
    if (atEnd) log.scrollTop = log.scrollHeight;
  }

  function attach(id, from, running = true) {
    if (stream) stream.close();
    if (from === 0) $('run-log').textContent = '';
    RunResult.clear();
    const run = { id, done: !running };
    state.run = run;
    setRunning(running, running ? 'running' : '');
    stream = StreamService.openRun(id, from, {
      onLine: appendLog,
      onDone(summary) {
        run.done = true;
        setRunning(false, `${summary.status} (exit ${summary.code})`, summary.status);
        $('run-notices').replaceChildren(...summary.notices.map((text) => el('li', { text })));
        RunResult.render(summary.result);
        handlers.onFinished();
      },
      onLost() {
        run.done = true;
        setRunning(false, 'connection lost', 'failed');
        $('run-error').textContent = 'Lost the connection to the run. Reload this page to see where it stands.';
      },
    });
  }

  // Output belongs to the action that produced it, so switching action starts from a clean panel.
  function clearOutput() {
    if (isRunning()) return;
    $('run-log').textContent = '';
    $('run-error').textContent = '';
    $('run-notices').replaceChildren();
    RunResult.clear();
    setRunning(false, '');
  }

  async function startRun() {
    $('run-error').textContent = '';
    $('run-notices').replaceChildren();
    const options = {
      keep_models: $('opt-keep-models').checked,
      keep_agent_data: $('opt-keep-data').checked && !$('opt-keep-data').disabled,
      sandbox_only: $('opt-sandbox-only').checked && !$('opt-sandbox-only').disabled,
      harness: $('opt-harness').value,
      confirm: $('opt-confirm').value.trim(),
    };
    $('opt-confirm').value = '';
    starting = true;
    handlers.onChange();
    try {
      const run = await ApiService.startRun($('run-action').value, AppState.payloadBase(), options);
      attach(run.id, 0);
    } catch (error) {
      $('run-error').textContent = error.message;
    } finally {
      starting = false;
      handlers.onChange();
    }
  }

  async function stopRun() {
    if (!state.run || !confirm('Stopping a run part-way can leave a half-finished deployment. Stop anyway?')) return;
    try { await ApiService.stopRun(state.run.id); } catch (error) { $('run-error').textContent = error.message; }
  }

  // Picks up a run that is already going, for example after a page reload.
  async function resume() {
    const run = await ApiService.currentRun();
    if (run) attach(run.id, 0, run.status === 'running');
  }

  function init(callbacks) {
    handlers = callbacks;
    $('opt-harness').append(...AppState.fieldOf('HARNESS_AGENT').choices.map((name) => el('option', { value: name, text: name })));
    $('run-action').addEventListener('change', () => {
      $('uninstall-options').hidden = $('run-action').value !== 'uninstall';
      $('opt-confirm').value = '';
      clearOutput();
      handlers.onChange();
    });
    $('opt-confirm').addEventListener('input', () => handlers.onChange());
    $('opt-keep-models').addEventListener('change', () => handlers.onChange());
    $('run-start').addEventListener('click', startRun);
    $('run-stop').addEventListener('click', stopRun);
  }

  return { init, resume, isRunning };
})();
