// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
'use strict';

(() => {
  const state = { schema: null, base: {}, hosts: {}, selected: '', run: null, previewTimer: null, previewSeq: 0,
    missing: [], missingExport: [], profileInvalid: false };
  const HOST_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$/;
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

  const selectedHost = () => (state.selected ? state.hosts[state.selected] : null);

  // One control for both the base form and the host overrides.
  // With prefill, the installer default is shown as the value; leaving it unchanged adds nothing to the profile.
  function makeControl(field, value, emptyLabel, onChange, prefill) {
    prefill = prefill && !field.auto;
    const shown = value || (prefill ? field.default : '');
    if (field.kind === 'select' || field.kind === 'flag') {
      const choices = field.kind === 'flag' ? ['1'] : field.choices;
      const select = el('select', { 'aria-label': field.key });
      if (!(prefill && field.default)) select.append(el('option', { value: '', text: emptyLabel }));
      for (const choice of choices) {
        const label = field.kind === 'flag' ? 'Yes (1)' : choice;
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
    state.missingExport = data.missing_export;
    state.usesExportedModel = data.uses_exported_model;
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

  const needsModel = () => ['install', 'inference'].includes($('run-action').value);

  function syncActions() {
    const labels = (keys) => keys.map((key) => fieldOf(key).label).join(', ');
    const blocked = needsModel() && state.missing.length > 0;
    $('run-start').disabled = !!(state.run && !state.run.done) || blocked || state.profileInvalid;
    $('run-blocked').textContent = blocked ? `Fill in the required settings (*) first: ${labels(state.missing)}.` : '';
    $('run-note').textContent = !blocked && needsModel() && state.usesExportedModel
      ? 'No model is set, so the installer will use the model already exported on this machine.' : '';
    $('export-zip').disabled = state.profileInvalid || state.missingExport.length > 0;
    const host = selectedHost();
    // An empty host value removes the setting, which means the installer default rather than the base value.
    const runtime = host && 'HARNESS_RUNTIME' in host ? host.HARNESS_RUNTIME : state.base.HARNESS_RUNTIME;
    const openshell = (runtime || 'host') === 'openshell';
    $('opt-sandbox-only').disabled = !openshell;
    $('opt-keep-data').disabled = openshell;
    $('uninstall-models').textContent = state.modelsDir
      ? `Downloaded models in ${state.modelsDir} are deleted unless you keep them.` : '';
    $('export-error').textContent = state.missingExport.length > 0
      ? `Fill in the required settings (*) first: ${labels(state.missingExport)}.` : '';
  }

  // ------------------------------------------------------------- hosts --
  function renderHosts() {
    const select = $('host-select');
    select.replaceChildren(el('option', { value: '', text: '(none: base profile only)' }));
    for (const name of Object.keys(state.hosts)) select.append(el('option', { value: name, text: name }));
    select.value = state.selected;
    $('host-remove').disabled = !state.selected;
    renderHostEditor();
  }

  function renderHostEditor() {
    const editor = $('host-editor');
    editor.replaceChildren();
    const overrides = selectedHost();
    if (!overrides) return;
    for (const key of Object.keys(overrides)) {
      const field = fieldOf(key);
      editor.append(el('div', { class: 'override' },
        el('code', { text: key }),
        makeControl(field, overrides[key], '(remove on this host)', (value) => { overrides[key] = value; schedulePreview(); }),
        el('button', { type: 'button', class: 'secondary', text: 'Drop', onclick: () => { delete overrides[key]; renderHostEditor(); schedulePreview(); } }),
        el('span', { class: 'error', 'data-host-error': key }),
      ));
    }
    const free = state.schema.fields.filter((f) => !(f.key in overrides));
    const picker = el('select', { 'aria-label': 'Setting to override' });
    for (const field of free) picker.append(el('option', { value: field.key, text: `${field.label} (${field.key})` }));
    editor.append(el('div', { class: 'override' }, picker,
      el('button', { type: 'button', class: 'secondary', text: 'Add override', onclick: () => {
        if (!picker.value) return;
        overrides[picker.value] = '';
        renderHostEditor();
        schedulePreview();
      } })));
  }

  function addHost() {
    const name = $('host-name').value.trim();
    $('host-error').textContent = '';
    if (!HOST_NAME.test(name)) { $('host-error').textContent = "Use letters, digits, '.', '_' and '-'."; return; }
    if (Object.keys(state.hosts).some((existing) => existing.toLowerCase() === name.toLowerCase())) {
      $('host-error').textContent = 'That host already exists (names are not case-sensitive).'; return;
    }
    state.hosts[name] = {};
    state.selected = name;
    $('host-name').value = '';
    renderHosts();
    schedulePreview();
  }

  function removeHost() {
    delete state.hosts[state.selected];
    state.selected = '';
    renderHosts();
    schedulePreview();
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
      data = await getJson('/api/preview', { base: payloadBase(), host: selectedHost() });
    } catch (error) {
      $('preview-status').textContent = `Preview failed: ${error.message}`;
      return;
    }
    if (seq !== state.previewSeq) return;
    for (const span of document.querySelectorAll('[data-error]')) span.textContent = '';
    for (const span of document.querySelectorAll('[data-host-error]')) span.textContent = '';
    const general = [];
    for (const [key, message] of Object.entries(data.errors)) {
      const span = document.querySelector(`[data-error="${key}"]`);
      if (span) span.textContent = message; else general.push(message);
    }
    for (const [key, message] of Object.entries(data.host_errors)) {
      const span = document.querySelector(`[data-host-error="${key}"]`);
      if (span) span.textContent = message; else general.push(`${key}: ${message}`);
    }
    const bad = Object.keys(data.errors).length + Object.keys(data.host_errors).length > 0;
    $('preview-status').textContent = bad
      ? `Fix the highlighted fields. ${general.join(' ')}`
      : (data.loader_ok ? 'Profile is valid.' : 'Profile rejected by the installer.');
    $('preview-warnings').replaceChildren(...data.warnings.map((text) => el('li', { text })));
    $('preview-base').textContent = data.base_text;
    $('preview-host-col').hidden = !state.selected;
    $('preview-host').textContent = state.selected ? data.host_text : '';
    $('preview-effective').textContent = data.loader_ok === null ? '' : (data.effective || '(no settings)');
    state.profileInvalid = bad;
    applyRequired(data);
  }

  // ------------------------------------------------------------ import --
  async function importInto(target) {
    $('import-error').textContent = '';
    if (!$('import-text').value.trim()) {
      $('import-error').textContent = 'Paste a profile or choose a file first.';
      return;
    }
    try {
      const { values } = await getJson('/api/parse', { text: $('import-text').value });
      if (target === 'host') {
        if (!state.selected) throw new Error('Select or add a host first.');
        state.hosts[state.selected] = values;
        renderHosts();
      } else {
        state.base = Object.fromEntries(Object.entries(values).filter(([, value]) => value !== ''));
        buildForm();
      }
      schedulePreview();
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
    state.hosts = hosts;
    state.selected = '';
    buildForm();
    renderHosts();
    schedulePreview();
    const count = Object.keys(hosts).length;
    $('import-text').value = '';
    $('import-note').textContent = `Loaded base.profile and ${count} host override${count === 1 ? '' : 's'} from ${file.name}.`;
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

  function attach(id, from) {
    if (from === 0) $('run-log').textContent = '';
    const source = new EventSource(`/api/runs/${id}/events?from=${from}`);
    state.run = { id, source, count: from, done: false };
    setRunning(true, 'running');
    source.onmessage = (event) => { state.run.count += 1; appendLog(JSON.parse(event.data)); };
    source.addEventListener('done', (event) => {
      const summary = JSON.parse(event.data);
      state.run.done = true;
      source.close();
      setRunning(false, `${summary.status} (exit ${summary.code})`, summary.status);
      $('run-notices').replaceChildren(...summary.notices.map((text) => el('li', { text })));
      refreshMachineState(true);
    });
    source.onerror = () => {
      source.close();
      if (!state.run.done) setTimeout(() => attach(id, state.run.count), 1000);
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
    try {
      const run = await getJson('/api/run', { action: $('run-action').value, base: payloadBase(), host: selectedHost(), options });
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
      const response = await api('/api/export', { base: payloadBase(), hosts: state.hosts });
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

  async function showPreflight() {
    const info = await getJson('/api/preflight');
    const chips = [
      chip(`python ${info.python}`, 'good', 'Python running this UI server'),
      chip(info.bash ? 'bash found' : 'bash missing', info.bash ? 'good' : 'bad'),
      chip(info.docker ? 'docker found' : 'docker not installed yet', info.docker ? 'good' : ''),
    ];
    if (info.is_root) chips.push(chip('running as root', 'bad'));
    if (info.sudo_without_password === false) {
      chips.push(chip('sudo needs a password', 'bad', 'Run sudo -v in a terminal first, or use passwordless sudo, before running from here.'));
    } else if (info.sudo_without_password) {
      chips.push(chip('sudo ready', 'good'));
    }
    if (info.state_dir_exists) chips.push(chip('existing deployment state', '', '~/.agent-harness-install exists on this machine'));
    const proxies = info.env_overrides.filter((key) => /proxy$/i.test(key));
    const others = info.env_overrides.filter((key) => !/proxy$/i.test(key));
    if (proxies.length) {
      chips.push(chip('using this machine\'s proxy', 'good',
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
    refreshPreview();
  }

  async function init() {
    state.schema = await getJson('/api/schema');
    buildForm();
    renderHosts();
    $('opt-harness').append(...fieldOf('HARNESS_AGENT').choices.map((name) => el('option', { value: name, text: name })));
    $('host-select').addEventListener('change', (event) => { state.selected = event.target.value; renderHosts(); schedulePreview(); });
    $('host-add').addEventListener('click', addHost);
    $('host-remove').addEventListener('click', removeHost);
    $('import-apply').addEventListener('click', () => importInto('base'));
    $('import-host').addEventListener('click', () => importInto('host'));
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
    getJson('/api/runs/current').then((run) => { if (run) attach(run.id, 0); }).catch(() => {});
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
