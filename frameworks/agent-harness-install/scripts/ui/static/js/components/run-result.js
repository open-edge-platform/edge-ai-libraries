/**
 * SPDX-FileCopyrightText: (C) 2026 Intel Corporation
 * SPDX-License-Identifier: Apache-2.0
 *
 * The card shown when a run finishes: the outcome, a first error and what was set up.
 */
'use strict';

const RunResult = (function () {
  const { $, el } = Dom;
  const ACTIONS = { install: 'Install', inference: 'Inference setup', status: 'Status check', uninstall: 'Uninstall' };
  const AGENT_LABELS = { openclaw: 'OpenClaw', 'deepagents-code': 'Deep Agents Code', hermes: 'Hermes' };
  const HINTS = {
    stopped: 'The run was stopped part-way, so the deployment may be half-finished. Check the status, or run it again.',
  };
  const TUNNEL_NOTE = 'These addresses are on the machine that runs the installer. '
    + 'If you reach it through an SSH tunnel, forward the port before opening a link.';

  const plural = (count) => `${count} warning${count === 1 ? '' : 's'}`;

  function clear() {
    $('run-result').hidden = true;
    $('run-result').replaceChildren();
  }

  function fact(name, value, note) {
    return el('div', {}, el('dt', {}, name, ...(note ? [Dom.info(note)] : [])), el('dd', {}, value));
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
    for (const endpoint of result.endpoints || []) rows.push(fact(endpoint.label, endpointValue(endpoint), TUNNEL_NOTE));
    return rows.length ? [el('dl', { class: 'result-facts' }, ...rows)] : [];
  }

  function render(result) {
    if (!result) return clear();
    // A status check of the deployment the last install made adds to that install's card instead of replacing it.
    let status = null;
    if (result.action === 'status' && result.deployment) {
      status = result;
      result = result.deployment;
    }
    const box = $('run-result');
    const word = result.action === 'status' && result.outcome === 'succeeded' ? 'finished' : result.outcome;
    const parts = [el('h3', { class: 'result-title' }, `${ACTIONS[result.action] || result.action} ${word}`,
      ...(result.outcome === 'failed' ? [Dom.info('The full output is in the log below.')] : []))];
    if (result.error) parts.push(el('p', { class: 'error', text: result.error }));
    if (result.warnings) parts.push(el('p', { class: 'result-warn', text: `${plural(result.warnings)} in the log below.` }));
    if (result.action === 'status' && result.outcome === 'succeeded' && !result.warnings) {
      parts.push(el('p', { class: 'note-ok', text: 'No warnings. The status output is in the log below.' }));
    }
    if (HINTS[result.outcome]) parts.push(el('p', { class: 'hint', text: HINTS[result.outcome] }));
    parts.push(...facts(result));
    if (result.action === 'install' || result.action === 'inference') {
      if (status) {
        const failed = status.outcome !== 'succeeded';
        const text = failed ? `Status check ${status.outcome}. ${status.error || 'Its output is in the log below.'}`
          : (status.warnings ? `Status check finished: ${plural(status.warnings)} in the log below.` : 'Status check finished with no warnings.');
        parts.push(el('p', { class: failed ? 'error' : (status.warnings ? 'result-warn' : 'note-ok'), text }));
      }
    }
    box.className = `result result--${result.outcome}`;
    box.replaceChildren(...parts);
    box.hidden = false;
    box.scrollIntoView({ block: 'nearest' });
    return undefined;
  }

  return { render, clear };
})();
