/**
 * SPDX-FileCopyrightText: (C) 2026 Intel Corporation
 * SPDX-License-Identifier: Apache-2.0
 *
 * The profile form: an always-visible Quick Setup section and, behind one toggle, the advanced sections.
 */
'use strict';

const ConfigForm = (function () {
  const { $, el } = Dom;
  const state = AppState.data;
  let onEdit = () => {};

  // With prefill, the installer default is shown as the value; an untouched control adds nothing to the profile.
  function makeControl(field, value, emptyLabel, onChange, prefill) {
    prefill = prefill && !field.auto;
    const shown = value || (prefill ? field.default : '');
    if (field.kind === 'select' || field.kind === 'flag') {
      const choices = field.kind === 'flag' ? ['1'] : field.choices;
      const select = el('select', { class: 'input', 'aria-label': field.key });
      if (!(prefill && field.default)) select.append(el('option', { value: '', text: emptyLabel }));
      for (const choice of choices) {
        const label = field.kind === 'flag' ? 'Yes' : (field.choice_labels[choice] || choice);
        select.append(el('option', { value: choice, text: label }));
      }
      select.value = shown;
      select.addEventListener('change', () => onChange(select.value));
      return select;
    }
    const input = el('input', { class: 'input', type: 'text', autocomplete: 'off', spellcheck: 'false', 'aria-label': field.key });
    input.placeholder = field.default || emptyLabel;
    input.value = shown;
    input.addEventListener('input', () => onChange(input.value.trim()));
    return input;
  }

  function fieldRow(field) {
    const star = el('span', { class: 'req', text: ' *' });
    star.hidden = true;
    const control = makeControl(field, state.base[field.key], field.kind === 'flag' ? 'No' : (field.auto ? '(automatic)' : ''), (value) => {
      // An edit is always kept, even when it equals the default: the installer treats an explicit value differently
      // from an unset one (for example 127.0.0.1 replaces a saved LAN address). Untouched controls stay absent.
      if (value === '') delete state.base[field.key]; else state.base[field.key] = value;
      applyVisibility();
      onEdit(field.key);
    }, true);
    control.id = `field-${field.key}`;
    return el('div', { class: 'field', 'data-key': field.key },
      el('div', { class: 'field-head' },
        el('label', { class: 'label', for: control.id }, field.label, star, el('code', { text: field.key })),
        ...(field.help ? [Dom.info(field.help)] : [])),
      control,
      el('span', { class: 'error', 'data-error': field.key }),
    );
  }

  let advancedOpen = false;

  function setAdvanced(open) {
    advancedOpen = open;
    const panel = $('advanced');
    const toggle = $('advanced-toggle');
    if (!panel || !toggle) return;
    panel.hidden = !open;
    toggle.setAttribute('aria-expanded', String(open));
    const attention = !open && [...flagged].some((key) => {
      const row = document.querySelector(`#advanced .field[data-key="${key}"]`);
      return row && !row.hidden;
    });
    toggle.textContent = open ? 'Hide advanced settings'
      : (attention ? 'Show advanced settings (needs attention)' : 'Show advanced settings');
  }

  // A field that needs attention must not sit behind the closed toggle; it is revealed once per problem,
  // so closing the toggle again is not undone by the next preview.
  let revealed = new Set();
  let flagged = new Set();

  function revealField(key) {
    flagged.add(key);
    if (revealed.has(key)) return;
    const row = document.querySelector(`#advanced .field[data-key="${key}"]`);
    if (!row || row.hidden) return;
    revealed.add(key);
    if (!advancedOpen) setAdvanced(true);
  }

  function build() {
    const form = $('form');
    form.replaceChildren();
    const sections = (group) => {
      const fields = el('div', { class: 'fields' });
      for (const field of state.schema.fields.filter((f) => f.group === group.id)) fields.append(fieldRow(field));
      return el('section', { id: `group-${group.id}`, class: group.essential ? 'essentials' : 'adv-section' },
        el('h3', { class: 'section-title', text: group.label }), fields);
    };
    const advanced = el('div', { id: 'advanced', hidden: true });
    for (const group of state.schema.groups) {
      if (group.essential) form.append(sections(group)); else advanced.append(sections(group));
    }
    const toggle = el('button', {
      id: 'advanced-toggle', type: 'button', class: 'btn btn-primary', 'aria-controls': 'advanced',
    });
    toggle.addEventListener('click', () => setAdvanced(!advancedOpen));
    form.append(toggle, el('p', { id: 'hidden-note', class: 'hint', hidden: true }), advanced);
    applyVisibility();
    const changed = state.schema.fields.some((f) => !state.schema.groups.find((g) => g.id === f.group).essential
      && state.base[f.key] !== undefined && (f.auto || state.base[f.key] !== f.default) && AppState.isVisible(f));
    setAdvanced(advancedOpen || changed);
  }

  function applyVisibility() {
    for (const row of document.querySelectorAll('#form .field')) {
      row.hidden = !AppState.isVisible(AppState.fieldOf(row.dataset.key));
    }
    for (const section of document.querySelectorAll('#form section')) {
      section.hidden = !section.querySelector('.field:not([hidden])');
    }
    // A value that does not apply is kept in the form but is not written to the profile.
    const unused = Object.keys(state.base).filter((key) => !AppState.isVisible(AppState.fieldOf(key)));
    const note = $('hidden-note');
    note.hidden = unused.length === 0;
    note.textContent = `Left out of the profile because it does not apply to the current choices: ${unused.join(', ')}.`;
  }

  // The server decides what is mandatory; the form only shows it.
  function applyRequired(data) {
    for (const row of document.querySelectorAll('#form .field')) {
      const key = row.dataset.key;
      const star = row.querySelector('.req');
      const reason = data.required[key];
      star.hidden = !(key in data.required);
      if (reason) {
        star.dataset.tooltip = reason;
        star.setAttribute('aria-label', `Required: ${reason}`);
        star.tabIndex = 0;
      } else {
        delete star.dataset.tooltip;
        star.removeAttribute('aria-label');
        star.removeAttribute('tabindex');
      }
      if (data.missing.includes(key)) {
        const span = row.querySelector('.error');
        if (!span.textContent) span.textContent = 'Required.';
        revealField(key);
      }
    }
    revealed = new Set([...revealed].filter((key) => flagged.has(key)));
    setAdvanced(advancedOpen);
  }

  // Returns the messages that belong to no field.
  function showErrors(errors) {
    for (const span of document.querySelectorAll('[data-error]')) span.textContent = '';
    flagged = new Set();
    const general = [];
    for (const [key, message] of Object.entries(errors)) {
      const span = document.querySelector(`[data-error="${key}"]`);
      if (span) { span.textContent = message; revealField(key); } else general.push(message);
    }
    return general;
  }

  function init(handlers) {
    onEdit = handlers.onEdit;
    build();
  }

  return { init, build, applyRequired, showErrors };
})();
