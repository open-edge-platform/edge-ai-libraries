/**
 * SPDX-FileCopyrightText: (C) 2026 Intel Corporation
 * SPDX-License-Identifier: Apache-2.0
 *
 * Status indicator (Stack C "Status pill"): a coloured dot plus a label.
 * "idle" is the one state added to the reference three, for neutral information such as "docker not installed yet".
 */
'use strict';

const StatusDot = (function () {
  const STATES = ['connected', 'connecting', 'disconnected', 'idle'];

  function render(node, status, text, tooltip) {
    const safe = STATES.includes(status) ? status : 'disconnected';
    node.textContent = text === undefined ? safe : text;
    node.className = `chip status-dot status-dot--${safe}`;
    if (tooltip) node.dataset.tooltip = tooltip; else delete node.dataset.tooltip;
  }

  function create(status, text, tooltip) {
    const node = document.createElement('span');
    render(node, status, text, tooltip);
    return node;
  }

  return { render, create };
})();
