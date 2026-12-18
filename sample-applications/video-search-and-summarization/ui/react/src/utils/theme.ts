// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

export type Theme = 'light' | 'dark';

export const THEME_STORAGE_KEY = 'vss-theme';

const isTheme = (value: unknown): value is Theme => value === 'light' || value === 'dark';

/** The persisted theme, or light when nothing valid was stored (or storage is unavailable). */
export const getStoredTheme = (): Theme => {
  try {
    const stored = window.localStorage.getItem(THEME_STORAGE_KEY);
    return isTheme(stored) ? stored : 'light';
  } catch {
    return 'light';
  }
};

/** Applies the theme to <html> so the OEP tokens and the Carbon remap recompute. */
export const applyTheme = (theme: Theme): void => {
  const root = document.documentElement;
  root.dataset.theme = theme;
  root.style.colorScheme = theme;
};

export const persistTheme = (theme: Theme): void => {
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // Storage can be blocked (private mode, policies); the theme still applies for this session.
  }
};
