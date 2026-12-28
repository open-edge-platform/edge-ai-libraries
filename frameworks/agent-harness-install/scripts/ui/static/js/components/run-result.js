/**
 * SPDX-FileCopyrightText: (C) 2026 Intel Corporation
 * SPDX-License-Identifier: Apache-2.0
 *
 * The card shown when a run finishes: the outcome, a first error, what was set up and what to do next.
 * Further follow-up actions belong in result.next (commands) or in the action row at the bottom.
 */
'use strict';

const RunResult = (function () {
  const { $, el } = Dom;
  const ACTIONS = { install: 'Install', inference: 'Inference setup', status: 'Status check', uninstall: 'Uninstall' };
  const AGENT_LABELS = { openclaw: 'OpenClaw', 'deepagents-code': 'Deep Agents Code', hermes: 'Hermes' };
  const HINTS = {
    failed: 'The full output is in the log below.',
    stopped: 'The run was stopped part-way, so the deployment may be half-finished. Check the status, or run it again.',
  };

  const plural = (count) => `${count} warning${count === 1 ? '' : 's'}`;

  function clear() {
    $('run-result').hidden = true;
    $('run-result').replaceChildren();
  }

  function fact(name, value) {
    return el('div', {}, el('dt', { text: name }), el('dd', {}, value));
  }

  function endpointValue(endpoint) {
    if (!endpoint.link) return el('code', { text: endpoint.url });
    return el('a', { href: endpoint.url, target: '_blank', rel: 'noopener noreferrer', text: endpoint.url });
  }

  function facts(result) {
    const rows = [];
    if (result.agent) rows.push(fact('Agent', AGENT_LABELS[result.agent] || result.agent));
    if (result.runtime) {
      const labels = AppState.fieldOf('HARNESS_RUNTIME').choice_labels || {};
      rows.push(fact('Isolation', labels[result.runtime] || result.runtime));
    }
    if (result.model) rows.push(fact('Model', el('code', { text: result.model })));
    for (const endpoint of result.endpoints || []) rows.push(fact(endpoint.label, endpointValue(endpoint)));
    return rows.length ? [el('dl', { class: 'result-facts' }, ...rows)] : [];
  }

  async function copy(button, text) {
    try {
      await navigator.clipboard.writeText(text);
      button.textContent = 'Copied';
    } catch (_) {
      button.textContent = 'Select and copy';
    }
  }

  function nextStep(step) {
    const button = el('button', { type: 'button', class: 'btn btn-secondary btn-sm', text: 'Copy' });
    button.addEventListener('click', () => copy(button, step.command));
    return el('div', { class: 'result-step' },
      el('p', { class: 'hint', text: step.label }),
      el('div', { class: 'result-cmd' }, el('code', { text: step.command }), button));
  }

  function render(result, callbacks) {
    if (!result) return clear();
    // A status check of the deployment the last install made adds to that install's card instead of replacing it.
    let status = null;
    if (result.action === 'status' && result.deployment) {
      status = result;
      result = result.deployment;
    }
    const box = $('run-result');
    const word = result.action === 'status' && result.outcome === 'succeeded' ? 'finished' : result.outcome;
    const parts = [el('h3', { class: 'result-title', text: `${ACTIONS[result.action] || result.action} ${word}` })];
    if (result.error) parts.push(el('p', { class: 'error', text: result.error }));
    if (result.warnings) parts.push(el('p', { class: 'result-warn', text: `${plural(result.warnings)} in the log below.` }));
    if (result.action === 'status' && result.outcome === 'succeeded' && !result.warnings) {
      parts.push(el('p', { class: 'note-ok', text: 'No warnings. The status output is in the log below.' }));
    }
    if (HINTS[result.outcome]) parts.push(el('p', { class: 'hint', text: HINTS[result.outcome] }));
    parts.push(...facts(result));
    if (result.endpoints) {
      parts.push(el('p', { class: 'hint', text: 'These addresses are on the machine that runs the installer. '
        + 'If you reach it through an SSH tunnel, forward the port before opening a link.' }));
    }
    if (result.next && result.next.length) {
      parts.push(el('h4', { class: 'result-sub', text: 'Next steps' }), ...result.next.map(nextStep));
      if (result.runtime === 'host') {
        parts.push(el('p', { class: 'hint', text: 'If the command is not found, open a new terminal so the updated PATH applies.' }));
      }
    }
    if (result.action === 'install' || result.action === 'inference') {
      if (status) {
        const failed = status.outcome !== 'succeeded';
        const text = failed ? `Status check ${status.outcome}. ${status.error || 'Its output is in the log below.'}`
          : (status.warnings ? `Status check finished: ${plural(status.warnings)} in the log below.` : 'Status check finished with no warnings.');
        parts.push(el('p', { class: failed ? 'error' : (status.warnings ? 'result-warn' : 'note-ok'), text }));
      }
      const check = el('button', { type: 'button', class: 'btn btn-secondary btn-sm', text: 'Check status' });
      check.addEventListener('click', callbacks.onStatus);
      parts.push(el('div', { class: 'result-actions' }, check));
    }
    box.className = `result result--${result.outcome}`;
    box.replaceChildren(...parts);
    box.hidden = false;
    box.scrollIntoView({ block: 'nearest' });
    return undefined;
  }

  return { render, clear };
})();
