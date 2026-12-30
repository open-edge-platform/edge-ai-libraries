/**
 * SPDX-FileCopyrightText: (C) 2026 Intel Corporation
 * SPDX-License-Identifier: Apache-2.0
 *
 * Small DOM helpers shared by the components.
 */
'use strict';

const Dom = (function () {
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

  // An (i) button: the CSS tooltip shows on hover and focus, and the label gives screen readers the same text.
  function setInfo(button, text) {
    button.hidden = !text;
    button.dataset.tooltip = text;
    button.setAttribute('aria-label', text);
  }

  function info(text) {
    const button = el('button', { type: 'button', class: 'icon-button info-btn', text: 'i' });
    setInfo(button, text);
    return button;
  }

  function initInfo() {
    for (const button of document.querySelectorAll('.info-btn')) setInfo(button, button.dataset.tooltip || '');
  }

  return { $, el, info, setInfo, initInfo };
})();
