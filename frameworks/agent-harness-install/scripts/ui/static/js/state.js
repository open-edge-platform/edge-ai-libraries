/**
 * SPDX-FileCopyrightText: (C) 2026 Intel Corporation
 * SPDX-License-Identifier: Apache-2.0
 *
 * The one shared mutable state of the page, plus the helpers that read it.
 */
'use strict';

const AppState = (function () {
  const data = {
    schema: null, base: {}, run: null, preflight: null, modelsDir: '',
    previewTimer: null, previewSeq: 0, deploymentSeq: 0, missing: [], profileInvalid: false, installError: '',
  };

  const fieldOf = (key) => data.schema.fields.find((f) => f.key === key);

  // An unset field counts as its default; an automatic one as empty.
  function effective(key) {
    if (key in data.base) return data.base[key];
    const field = fieldOf(key);
    return field.auto ? '' : field.default;
  }

  function holds(rule) {
    if (rule.all) return rule.all.every(holds);
    if (rule.any) return rule.any.some(holds);
    const value = effective(rule.key);
    if ('value' in rule) return value === rule.value;
    if ('not' in rule) return value !== rule.not;
    return value !== '';
  }

  // A hidden field (its show_if is not met) is left out of every request.
  function isVisible(field) {
    return !field.show_if || holds(field.show_if);
  }

  function payloadBase() {
    const out = {};
    for (const [key, value] of Object.entries(data.base)) {
      if (value !== '' && isVisible(fieldOf(key))) out[key] = value;
    }
    return out;
  }

  const needsModel = () => document.getElementById('run-action').value === 'install';

  return { data, fieldOf, isVisible, payloadBase, needsModel };
})();
