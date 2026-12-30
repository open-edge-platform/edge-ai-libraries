// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { useEffect } from 'react';
import { useAppDispatch } from '../redux/store';
import { UIActions } from '../redux/ui/ui.slice';

const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform);

/** Shortcut labels for tooltips and their `aria-keyshortcuts` form. */
export const PANEL_SHORTCUTS = {
  sidebar: { label: isMac ? '⌘B' : 'Ctrl+B', aria: isMac ? 'Meta+B' : 'Control+B' },
  rail: { label: isMac ? '⌥⌘B' : 'Ctrl+Alt+B', aria: isMac ? 'Alt+Meta+B' : 'Control+Alt+B' },
} as const;

const isEditable = (target: EventTarget | null): boolean =>
  target instanceof HTMLElement &&
  (target.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName));

/** Ctrl/⌘+B toggles the sidebar and Ctrl/⌘+Alt+B the right panel. */
export const usePanelShortcuts = (): void => {
  const dispatch = useAppDispatch();

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const mod = isMac ? event.metaKey && !event.ctrlKey : event.ctrlKey && !event.metaKey;
      if (!mod || event.shiftKey || event.repeat || event.code !== 'KeyB') return;
      // AltGr arrives as Ctrl+Alt on some layouts, so leave it to text fields.
      if (event.altKey && isEditable(event.target)) return;
      event.preventDefault();
      dispatch(event.altKey ? UIActions.toggleRail() : UIActions.toggleSidebar());
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [dispatch]);
};
