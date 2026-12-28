/**
 * SPDX-FileCopyrightText: (C) 2026 Intel Corporation
 * SPDX-License-Identifier: Apache-2.0
 *
 * The profile form: one collapsible group per schema group, one row per field.
 */
'use strict';

const ConfigForm = (function () {
  const { $, el } = Dom;
  const state = AppState.data;
  let onEdit = () => {};

  // With prefill, the installer default is shown as the value; leaving it unchanged adds nothing to the profile.
  function makeControl(field, value, emptyLabel, onChange, prefill) {
    prefill = prefill && !field.auto;
    const shown = value || (prefill ? field.default : '');
    if (field.kind === 'select' || field.kind === 'flag') {
      const choices = field.kind === 'flag' ? ['1'] : field.choices;
      const select = el('select', { class: 'input', 'aria-label': field.key });
      if (!(prefill && field.default)) select.append(el('option', { value: '', text: emptyLabel }));
      for (const choice of choices) {
        const label = field.kind === 'flag' ? 'Yes' : choice;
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
    return el('label', { class: 'field', 'data-key': field.key },
      el('span', { class: 'label' }, field.label, star, el('code', { text: field.key })),
      makeControl(field, state.base[field.key], field.kind === 'flag' ? 'No' : (field.auto ? '(automatic)' : ''), (value) => {
        if (value === '' || (!field.auto && value === field.default)) delete state.base[field.key]; else state.base[field.key] = value;
        applyVisibility();
        onEdit(field.key);
      }, true),
      el('span', { class: 'help', text: field.help }),
      el('span', { class: 'error', 'data-error': field.key }),
    );
  }

  function build() {
    const form = $('form');
    form.replaceChildren();
    for (const group of state.schema.groups) {
      const details = el('details', { id: `group-${group.id}`, class: 'group' }, el('summary', { text: group.label }));
      details.open = group.id === 'deployment' || group.id === 'model';
      const fields = el('div', { class: 'fields' });
      for (const field of state.schema.fields.filter((f) => f.group === group.id)) fields.append(fieldRow(field));
      details.append(fields);
      form.append(details);
    }
    applyVisibility();
  }

  function applyVisibility() {
    for (const row of document.querySelectorAll('#form .field')) {
      row.hidden = !AppState.isVisible(AppState.fieldOf(row.dataset.key));
    }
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
      }
    }
  }

  // Returns the messages that belong to no field.
  function showErrors(errors) {
    for (const span of document.querySelectorAll('[data-error]')) span.textContent = '';
    const general = [];
    for (const [key, message] of Object.entries(errors)) {
      const span = document.querySelector(`[data-error="${key}"]`);
      if (span) span.textContent = message; else general.push(message);
    }
    return general;
  }

  function init(handlers) {
    onEdit = handlers.onEdit;
    build();
  }

  return { init, build, applyRequired, showErrors };
})();
