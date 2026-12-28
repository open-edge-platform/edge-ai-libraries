/**
 * SPDX-FileCopyrightText: (C) 2026 Intel Corporation
 * SPDX-License-Identifier: Apache-2.0
 *
 * Theme management (Stack C pattern): data-theme on <html>, the choice kept in localStorage.
 * Loaded in <head> so the theme is set before the first paint.
 */
'use strict';

const ThemeManager = (function () {
  const THEME_KEY = 'ahi-theme';

  // Saved choice, then the OS dark preference, else light (Stack C rule).
  function detectInitialTheme() {
    try {
      const saved = localStorage.getItem(THEME_KEY);
      if (saved === 'light' || saved === 'dark') return saved;
    } catch (_err) {
      /* localStorage unavailable (e.g. private browsing) */
    }
    if (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) return 'dark';
    return 'light';
  }

  function syncToggle(theme, themeToggle) {
    if (!themeToggle) return;
    const label = theme === 'light' ? 'Switch to dark mode' : 'Switch to light mode';
    themeToggle.setAttribute('aria-label', label);
    themeToggle.dataset.tooltip = label;
    themeToggle.textContent = theme === 'light' ? '\u263e' : '\u263c';
  }

  function applyTheme(theme, themeToggle) {
    const next = theme === 'light' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    syncToggle(next, themeToggle);
    try {
      localStorage.setItem(THEME_KEY, next);
    } catch (_err) {
      /* ignore persistence failure */
    }
  }

  function toggleTheme(themeToggle) {
    const current = document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
    applyTheme(current === 'light' ? 'dark' : 'light', themeToggle);
  }

  return { detectInitialTheme, syncToggle, applyTheme, toggleTheme };
})();

document.documentElement.setAttribute('data-theme', ThemeManager.detectInitialTheme());
