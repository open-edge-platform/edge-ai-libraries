// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
'use strict';

(() => {
  const state = { schema: null, base: {}, run: null, previewTimer: null, previewSeq: 0, deploymentSeq: 0,
    missing: [], missingExport: [], profileInvalid: false };
  const $ = (id) => document.getElementById(id);

  function el(tag, props, ...children) {
    const node = document.createElement(tag);
    for (const [name, value] of Object.entries(props || {})) {
      if (name === 'text') node.textContent = value;
      else if (name.startsWith('on')) node.addEventListener(name.slice(2), value);
      else node.setAttribute(name, value);
    }
    node.append(...children);
    return node;
  }

  async function api(path, body) {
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

  const getJson = async (path, body) => (await api(path, body)).json();
  const fieldOf = (key) => state.schema.fields.find((f) => f.key === key);

  // A hidden field (its show_if is not met) is left out of every request.
  function isVisible(field) {
    return !field.show_if || state.base[field.show_if.key] === field.show_if.value;
  }

  function payloadBase() {
    const out = {};
    for (const [key, value] of Object.entries(state.base)) {
      if (value !== '' && isVisible(fieldOf(key))) out[key] = value;
    }
    return out;
  }

  // With prefill, the installer default is shown as the value; leaving it unchanged adds nothing to the profile.
  function makeControl(field, value, emptyLabel, onChange, prefill) {
    prefill = prefill && !field.auto;
    const shown = value || (prefill ? field.default : '');
    if (field.kind === 'select' || field.kind === 'flag') {
      const choices = field.kind === 'flag' ? ['1'] : field.choices;
      const select = el('select', { 'aria-label': field.key });
      if (!(prefill && field.default)) select.append(el('option', { value: '', text: emptyLabel }));
      for (const choice of choices) {
        const label = field.kind === 'flag' ? 'Yes' : choice;
        select.append(el('option', { value: choice, text: label }));
      }
      select.value = shown;
      select.addEventListener('change', () => onChange(select.value));
      return select;
    }
    const input = el('input', { type: 'text', autocomplete: 'off', spellcheck: 'false', 'aria-label': field.key });
    input.placeholder = field.default || emptyLabel;
    input.value = shown;
    input.addEventListener('input', () => onChange(input.value.trim()));
    return input;
  }

  function fieldRow(field) {
    const row = el('div', { class: 'field', 'data-key': field.key });
    const star = el('span', { class: 'req', text: ' *' });
    star.hidden = true;
    row.append(
      el('label', {}, field.label, star, el('code', { text: field.key })),
      makeControl(field, state.base[field.key], field.kind === 'flag' ? 'No' : (field.auto ? '(automatic)' : ''), (value) => {
        if (value === '' || (!field.auto && value === field.default)) delete state.base[field.key]; else state.base[field.key] = value;
        applyVisibility();
        schedulePreview();
        if (field.key === 'HARNESS_STATE_DIRNAME') showDeployment().catch(() => {});
      }, true),
      el('span', { class: 'help', text: field.help }),
      el('span', { class: 'error', 'data-error': field.key }),
    );
    return row;
  }

  function buildForm() {
    const form = $('form');
    form.replaceChildren();
    const subnav = $('subnav');
    subnav.replaceChildren();
    for (const group of state.schema.groups) {
      const details = el('details', { id: `group-${group.id}` }, el('summary', { text: group.label }));
      details.open = group.id === 'deployment' || group.id === 'model';
      const fields = el('div', { class: 'fields' });
      for (const field of state.schema.fields.filter((f) => f.group === group.id)) fields.append(fieldRow(field));
      details.append(fields);
      form.append(details);
      subnav.append(el('a', { href: `#group-${group.id}`, text: group.label }));
    }
    applyVisibility();
  }

  function applyVisibility() {
    for (const row of document.querySelectorAll('#form .field')) {
      const key = row.dataset.key;
      row.hidden = !isVisible(fieldOf(key));
    }
  }

  // The server decides what is mandatory; the form only shows it and holds Start/Download back.
  function applyRequired(data) {
    state.missing = data.missing;
    state.modelsDir = data.models_dir;
    for (const row of document.querySelectorAll('#form .field')) {
      const key = row.dataset.key;
      const star = row.querySelector('.req');
      star.hidden = !(key in data.required);
      star.title = data.required[key] || '';
      if (data.missing.includes(key)) {
        const span = row.querySelector('.error');
        if (!span.textContent) span.textContent = 'Required.';
      }
    }
    syncActions();
  }

  const needsModel = () => $('run-action').value === 'install';

  function syncActions() {
    const labels = (keys) => keys.map((key) => fieldOf(key).label).join(', ');
    const blocked = needsModel() && state.missing.length > 0;
    const running = !!(state.run && !state.run.done);
    const unconfirmed = $('run-action').value === 'uninstall' && $('opt-confirm').value.trim() !== 'uninstall';
    $('run-start').disabled = running || blocked || unconfirmed || state.profileInvalid;
    $('run-blocked').textContent = blocked ? `Fill in the required settings (*) first: ${labels(state.missing)}.` : '';
    $('export-zip').disabled = running || state.profileInvalid || state.missing.length > 0;
    for (const control of document.querySelectorAll('#form input, #form select, #import input, #import textarea, #import-apply')) {
      control.disabled = running;
    }
    const openshell = (state.base.HARNESS_RUNTIME || 'host') === 'openshell';
    $('opt-sandbox-only').disabled = !openshell;
    $('opt-keep-data').disabled = openshell;
    $('uninstall-models').textContent = state.modelsDir
      ? `Downloaded models in ${state.modelsDir} are deleted unless you keep them.` : '';
    $('export-error').textContent = state.missing.length > 0
      ? `Fill in the required settings (*) first: ${labels(state.missing)}.` : '';
    if (state.preflight) renderPreflight();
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
      data = await getJson('/api/preview', { base: payloadBase() });
    } catch (error) {
      $('preview-status').textContent = `Preview failed: ${error.message}`;
      return;
    }
    if (seq !== state.previewSeq) return;
    for (const span of document.querySelectorAll('[data-error]')) span.textContent = '';
    const general = [];
    for (const [key, message] of Object.entries(data.errors)) {
      const span = document.querySelector(`[data-error="${key}"]`);
      if (span) span.textContent = message; else general.push(message);
    }
    const bad = Object.keys(data.errors).length > 0;
    $('preview-status').textContent = bad
      ? `Fix the highlighted fields. ${general.join(' ')}`
      : (data.loader_ok ? 'Profile is valid.' : 'Profile rejected by the installer.');
    $('preview-warnings').replaceChildren(...data.warnings.map((text) => el('li', { text })));
    $('preview-base').textContent = data.base_text || '(no settings)';
    state.profileInvalid = bad;
    applyRequired(data);
  }

  // ------------------------------------------------------------ import --
  async function importText() {
    $('import-error').textContent = '';
    $('import-note').textContent = '';
    if (!$('import-text').value.trim()) {
      $('import-error').textContent = 'Paste a profile or choose a file first.';
      return;
    }
    try {
      const { values } = await getJson('/api/parse', { text: $('import-text').value });
      state.base = Object.fromEntries(Object.entries(values).filter(([, value]) => value !== ''));
      buildForm();
      schedulePreview();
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
    const { base, hosts } = await getJson('/api/parse', { zip: btoa(binary) });
    state.base = Object.fromEntries(Object.entries(base).filter(([, value]) => value !== ''));
    buildForm();
    schedulePreview();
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

  // --------------------------------------------------------------- run --
  function setRunning(running, label, outcome) {
    $('run-stop').disabled = !running;
    $('run-status').textContent = label;
    $('run-status').dataset.state = running ? 'running' : (outcome || '');
    syncActions();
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

  function attach(id, from, running = true, failures = 0) {
    if (from === 0) $('run-log').textContent = '';
    const source = new EventSource(`/api/runs/${id}/events?from=${from}`);
    const run = { id, source, count: from, done: !running };
    state.run = run;
    setRunning(running, running ? 'running' : '');
    source.onmessage = (event) => { run.count += 1; failures = 0; appendLog(JSON.parse(event.data)); };
    source.addEventListener('done', (event) => {
      const summary = JSON.parse(event.data);
      run.done = true;
      source.close();
      setRunning(false, `${summary.status} (exit ${summary.code})`, summary.status);
      $('run-notices').replaceChildren(...summary.notices.map((text) => el('li', { text })));
      refreshMachineState(true);
    });
    source.onerror = () => {
      source.close();
      if (run.done || state.run !== run) return;
      // A restarted server no longer knows this run, so stop retrying and give the form back.
      if (failures >= 5) {
        run.done = true;
        setRunning(false, 'connection lost');
        $('run-error').textContent = 'Lost the connection to the run. Reload this page to see where it stands.';
        return;
      }
      setTimeout(() => attach(id, run.count, true, failures + 1), 1000);
    };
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
    syncActions();
    try {
      const run = await getJson('/api/run', { action: $('run-action').value, base: payloadBase(), options });
      attach(run.id, 0);
    } catch (error) {
      $('run-error').textContent = error.message;
    }
  }

  async function stopRun() {
    if (!state.run || !confirm('Stopping a run part-way can leave a half-finished deployment. Stop anyway?')) return;
    try { await api(`/api/runs/${state.run.id}/stop`, {}); } catch (error) { $('run-error').textContent = error.message; }
  }

  // ------------------------------------------------------------ export --
  async function exportZip() {
    $('export-error').textContent = '';
    try {
      const response = await api('/api/export', { base: payloadBase(), hosts: {} });
      const url = URL.createObjectURL(await response.blob());
      const link = el('a', { href: url, download: 'agent-harness-profiles.zip' });
      document.body.append(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (error) {
      $('export-error').textContent = error.message;
    }
  }

  // ----------------------------------------------------------- preflight --
  function chip(text, level, title) {
    return el('span', { class: level || '', text, title: title || '' });
  }

  // Validates the rule before installing it, so a typo cannot break sudo.
  const SUDO_GRANT = 'f=$(mktemp) && echo "$USER ALL=(ALL) NOPASSWD:ALL" > "$f" && sudo visudo -cf "$f" '
    + '&& sudo install -m 0440 -o root -g root "$f" /etc/sudoers.d/ahi-ui; rm -f "$f"';

  async function copySudoGrant() {
    try {
      await navigator.clipboard.writeText(SUDO_GRANT);
      $('sudo-copy').textContent = 'Copied';
    } catch (_) {
      window.getSelection().selectAllChildren($('sudo-grant'));
      $('sudo-copy').textContent = 'Selected: press Ctrl+C';
    }
  }

  // Steps that would call sudo for the current action and form, minus the ones a SKIP_* setting turns off.
  function sudoNeeds() {
    if (!state.preflight || !needsModel()) return [];
    const skipped = (key) => state.base[key] === '1';
    return Object.entries(state.preflight.sudo_steps || {}).filter(([key]) => !skipped(key)).map(([, why]) => why);
  }

  async function showPreflight() {
    state.preflight = await getJson('/api/preflight');
    renderPreflight();
    await showDeployment();
  }

  // Cheap enough to repeat on every edit of the state directory name; the full preflight also runs sudo.
  async function showDeployment() {
    if (!state.preflight) return;
    const dirname = encodeURIComponent(state.base.HARNESS_STATE_DIRNAME || '');
    const seq = ++state.deploymentSeq;
    const deployment = await getJson(`/api/deployment?state_dirname=${dirname}`);
    if (seq !== state.deploymentSeq) return;
    state.preflight.deployment = deployment;
    renderPreflight();
  }

  const AGENT_LABELS = { openclaw: 'OpenClaw', 'deepagents-code': 'Deep Agents Code', hermes: 'Hermes' };

  function deploymentChip(deployment) {
    const label = (name) => AGENT_LABELS[name] || name;
    const parts = [];
    if (deployment.agent) parts.push(`${label(deployment.agent)} on host`);
    if (deployment.openshell_agents.length) parts.push(`${deployment.openshell_agents.map(label).join(', ')} in OpenShell`);
    if (parts.length) return chip(`installed: ${parts.join(' + ')}`, 'good', 'Read from the installer state on this machine.');
    if (deployment.inference) return chip('installed: inference only', 'good', 'The model server is set up but no agent is installed.');
    return chip('no agent harness installed', '', 'This machine has no agent harness or inference deployment from this installer.');
  }

  function renderPreflight() {
    const info = state.preflight;
    const chips = [
      chip(`python ${info.python}`, 'good', 'Python running this UI server'),
      chip(info.bash ? 'bash found' : 'bash missing', info.bash ? 'good' : 'bad'),
      chip(info.docker ? 'docker found' : 'docker not installed yet', info.docker ? 'good' : ''),
    ];
    if (info.is_root) chips.push(chip('running as root', 'bad'));
    const needs = sudoNeeds();
    if (info.sudo_without_password === false && needs.length) {
      chips.push(chip('sudo needs a password', 'bad', 'A run from here cannot type a sudo password. See the commands in the Run section.'));
    } else if (info.sudo_without_password) {
      chips.push(chip('sudo ready', 'good'));
    }
    $('sudo-help').hidden = !needs.length;
    $('sudo-why').textContent = `This run needs sudo to ${needs.join(', ')}, and this account needs a password for sudo. `
      + 'In a terminal on this machine, run this once to allow passwordless sudo for your user, then reload this page. '
      + 'Or install those prerequisites yourself with ./startup.sh and set the matching Skip options above.';
    if (info.deployment) chips.push(deploymentChip(info.deployment));
    const proxies = info.env_overrides.filter((key) => /proxy$/i.test(key));
    const others = info.env_overrides.filter((key) => !/proxy$/i.test(key));
    if (proxies.length) {
      chips.push(chip('proxy from the server\'s environment', 'good',
        `Taken from the environment (${proxies.join(', ')}). It overrides the Proxy fields below, which is normal on a proxied network.`));
    }
    if (others.length) {
      chips.push(chip(`overridden by environment: ${others.join(', ')}`, 'bad',
        'These variables are set in the shell that started the UI and win over the form and profile values. Unset them and restart the UI to change them here.'));
    }
    $('preflight').replaceChildren(...chips);
  }

  async function quit() {
    if (!confirm('Stop the UI server? A run in progress is stopped too.')) return;
    try { await api('/api/shutdown', {}); } catch (_) { /* server already gone */ }
    document.body.replaceChildren(el('p', { text: 'The UI has stopped. You can close this tab.' }));
  }

  // The exported-model check reads this machine's disk, so re-read it after a run and on return to the tab.
  // The preflight runs `sudo -n true`, which renews cached sudo credentials, so only a finished run repeats it.
  function refreshMachineState(withPreflight) {
    if (withPreflight) showPreflight().catch(() => {});
    else showDeployment().catch(() => {});
    refreshPreview();
  }

  async function init() {
    state.schema = await getJson('/api/schema');
    buildForm();
    $('opt-harness').append(...fieldOf('HARNESS_AGENT').choices.map((name) => el('option', { value: name, text: name })));
    $('sudo-grant').textContent = SUDO_GRANT;
    $('sudo-copy').addEventListener('click', copySudoGrant);
    $('import-apply').addEventListener('click', importText);
    $('import-file').addEventListener('change', async (event) => {
      const file = event.target.files[0];
      if (file) await importFile(file);
      event.target.value = '';
    });
    $('run-action').addEventListener('change', () => {
      $('uninstall-options').hidden = $('run-action').value !== 'uninstall';
      $('opt-confirm').value = '';
      syncActions();
    });
    $('opt-confirm').addEventListener('input', syncActions);
    $('run-start').addEventListener('click', startRun);
    $('run-stop').addEventListener('click', stopRun);
    $('export-zip').addEventListener('click', exportZip);
    $('quit').addEventListener('click', quit);
    showPreflight().catch(() => {});
    trackSections();
    refreshPreview();
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible' && !(state.run && !state.run.done)) refreshMachineState();
    });
    getJson('/api/runs/current').then((run) => { if (run) attach(run.id, 0, run.status === 'running'); }).catch(() => {});
  }

  function trackSections() {
    const nav = document.querySelector('.sidebar nav');
    // Read lazily: the form (and its sub links) is rebuilt on import.
    const items = () => [...nav.querySelectorAll('a')].map((link) => ({ link, section: document.querySelector(link.getAttribute('href')) }));
    let queued = false;
    let pinned = null;
    let pinSeen = false;
    const mark = (list, current) => {
      list.forEach(({ link }, i) => (i === current ? link.setAttribute('aria-current', 'location') : link.removeAttribute('aria-current')));
      const inGroup = current >= 0 && list[current].link.closest('.subnav') !== null;
      nav.querySelector('a[href="#profile"]').toggleAttribute('data-parent', inGroup);
    };
    const update = () => {
      queued = false;
      const list = items();
      if (pinned) {
        const target = list.find(({ link }) => link.getAttribute('href') === pinned);
        const box = target && target.section.getBoundingClientRect();
        if (box && box.bottom > 0 && box.top < window.innerHeight) { pinSeen = true; return; }
        if (box && !pinSeen) return;
        pinned = null;
      }
      const root = document.documentElement;
      // Only over the last third of a screenful does the cut-off slide down to the viewport bottom, so
      // short trailing sections (Export) are still reached without stealing the highlight from a long one (Run).
      const max = root.scrollHeight - window.innerHeight;
      const start = Math.max(0, max - window.innerHeight * 0.3);
      const progress = max > start ? Math.min(1, Math.max(0, (window.scrollY - start) / (max - start))) : 0;
      const cutoff = 110 + (window.innerHeight - 110) * progress;
      let current = 0;
      list.forEach(({ section }, i) => { if (section.getBoundingClientRect().top <= cutoff) current = i; });
      mark(list, current);
    };
    const schedule = () => { if (!queued) { queued = true; requestAnimationFrame(update); } };
    // The last sections cannot scroll to the top, so a clicked link stays active until the user scrolls.
    nav.addEventListener('click', (event) => {
      const link = event.target.closest('a');
      if (!link) return;
      pinned = link.getAttribute('href');
      pinSeen = false;
      const list = items();
      mark(list, list.findIndex((item) => item.link === link));
      const group = document.querySelector(pinned);
      if (group instanceof HTMLDetailsElement) group.open = true;
    });
    ['wheel', 'touchmove', 'keydown'].forEach((type) => window.addEventListener(type, () => { pinned = null; schedule(); }, { passive: true }));
    window.addEventListener('scroll', schedule, { passive: true });
    window.addEventListener('resize', schedule);
    new ResizeObserver(schedule).observe(document.querySelector('main'));
    update();
  }

  init().catch((error) => { document.body.replaceChildren(el('p', { class: 'error', text: `Could not start the UI: ${error.message}` })); });
})();
