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
    previewTimer: null, previewSeq: 0, deploymentSeq: 0, missing: [], profileInvalid: false,
  };

  const fieldOf = (key) => data.schema.fields.find((f) => f.key === key);

  // A hidden field (its show_if is not met) is left out of every request.
  function isVisible(field) {
    return !field.show_if || data.base[field.show_if.key] === field.show_if.value;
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
