// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { FocusEvent, PointerEvent, useCallback, useEffect, useRef, useState } from 'react';

/** Hover intent before a collapsed panel peeks open, so passing pointers do not flicker it. */
export const PEEK_OPEN_DELAY_MS = 250;
/** Grace period before a peek closes, so brief exits (e.g. overshooting the border) are forgiven. */
export const PEEK_CLOSE_DELAY_MS = 300;

/** Elements marked with this attribute (the edge handle, "reopen" icons) never start a peek. */
export const PEEK_IGNORE_ATTR = 'data-peek-ignore';

const safeMatches = (el: Element | null | undefined, selector: string) => {
  try {
    return !!el?.matches(selector);
  } catch {
    return false;
  }
};

// Dialogs opened from inside the panel (delete confirmation, history) hold the peek open.
const isDialogOpen = () => !!document.querySelector('.cds--modal.is-visible');
const isInDialog = (el: Element) => !!el.closest('.cds--modal');

/**
 * Auto-hide behaviour for a collapsed side panel: hovering it (or tabbing into it)
 * shows the full panel floating over the page. Clicks inside act normally; the
 * peek closes when the pointer leaves, focus leaves (keyboard peek) or on Escape.
 * Only the panel's own toggle pins it open. Touch input never peeks.
 */
export function usePanelPeek<T extends HTMLElement>(collapsed: boolean) {
  const ref = useRef<T>(null);
  const [peek, setPeek] = useState(false);
  const openTimer = useRef<number | undefined>(undefined);
  const closeTimer = useRef<number | undefined>(undefined);
  const viaKeyboard = useRef(false);
  // After Escape, a pointer still inside must leave before it can peek again.
  const suppressed = useRef(false);

  const clearOpen = () => {
    window.clearTimeout(openTimer.current);
    openTimer.current = undefined;
  };
  const clearClose = () => {
    window.clearTimeout(closeTimer.current);
    closeTimer.current = undefined;
  };

  const close = useCallback(() => {
    clearOpen();
    clearClose();
    viaKeyboard.current = false;
    setPeek(false);
  }, []);

  const scheduleClose = useCallback(() => {
    clearClose();
    const check = () => {
      closeTimer.current = undefined;
      if (isDialogOpen()) {
        closeTimer.current = window.setTimeout(check, PEEK_CLOSE_DELAY_MS);
        return;
      }
      const el = ref.current;
      // Still hovered, or keyboard focus still inside: the matching leave event reschedules.
      if (safeMatches(el, ':hover')) return;
      if (viaKeyboard.current && el?.contains(document.activeElement)) return;
      close();
    };
    closeTimer.current = window.setTimeout(check, PEEK_CLOSE_DELAY_MS);
  }, [close]);

  // Pinning (or any other expand) ends the peek: state is reset during render,
  // timers and flags in the effect.
  const [wasCollapsed, setWasCollapsed] = useState(collapsed);
  if (wasCollapsed !== collapsed) {
    setWasCollapsed(collapsed);
    if (!collapsed) setPeek(false);
  }
  useEffect(() => {
    if (collapsed) return;
    suppressed.current = false;
    viaKeyboard.current = false;
    window.clearTimeout(openTimer.current);
    window.clearTimeout(closeTimer.current);
    openTimer.current = undefined;
    closeTimer.current = undefined;
  }, [collapsed]);

  useEffect(
    () => () => {
      window.clearTimeout(openTimer.current);
      window.clearTimeout(closeTimer.current);
    },
    [],
  );

  useEffect(() => {
    if (!peek) return undefined;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || isDialogOpen()) return;
      const el = ref.current;
      const hadFocus = !!el?.contains(document.activeElement);
      suppressed.current = safeMatches(el, ':hover');
      close();
      // The focused item may be hidden by the collapse; hand focus to the panel's toggle.
      if (hadFocus) el?.querySelector<HTMLElement>(`button[${PEEK_IGNORE_ATTR}]`)?.focus();
    };
    // Dialogs rendered inside the panel swallow the pointer's leave, and removing them
    // synthesises none, so track where the pointer actually is while peeking.
    const onOver = (event: Event) => {
      const target = event.target as Element | null;
      const inside = !!target && !!ref.current?.contains(target) && !isInDialog(target);
      if (inside) clearClose();
      else if (closeTimer.current === undefined) scheduleClose();
    };
    document.addEventListener('keydown', onKey);
    document.addEventListener('pointerover', onOver);
    return () => {
      document.removeEventListener('keydown', onKey);
      document.removeEventListener('pointerover', onOver);
    };
  }, [peek, close, scheduleClose]);

  const onPointerOver = (event: PointerEvent<T>) => {
    // React bubbles events from portaled dialogs up to the panel; they are not panel hovers.
    if (!collapsed || event.pointerType === 'touch' || isInDialog(event.target as Element)) return;
    clearClose();
    if (peek || suppressed.current) return;
    if ((event.target as Element).closest(`[${PEEK_IGNORE_ATTR}]`)) {
      clearOpen();
      return;
    }
    if (openTimer.current === undefined) {
      openTimer.current = window.setTimeout(() => {
        openTimer.current = undefined;
        viaKeyboard.current = false;
        setPeek(true);
      }, PEEK_OPEN_DELAY_MS);
    }
  };

  const onPointerLeave = (event: PointerEvent<T>) => {
    if (event.pointerType === 'touch') return;
    suppressed.current = false;
    clearOpen();
    if (peek) scheduleClose();
  };

  const onFocus = (event: FocusEvent<T>) => {
    if (!collapsed) return;
    // Focus returning inside (e.g. from a closed dialog) must not hold a pointer peek open.
    if (peek) {
      if (viaKeyboard.current) clearClose();
      return;
    }
    const target = event.target as Element;
    if (target.closest(`[${PEEK_IGNORE_ATTR}]`) || !safeMatches(target, ':focus-visible')) return;
    viaKeyboard.current = true;
    setPeek(true);
  };

  const onBlur = (event: FocusEvent<T>) => {
    if (!peek || !viaKeyboard.current) return;
    const next = event.relatedTarget as Node | null;
    if (next && ref.current?.contains(next)) return;
    if (safeMatches(ref.current, ':hover') || isDialogOpen()) {
      scheduleClose();
      return;
    }
    close();
  };

  return { ref, peek, handlers: { onPointerOver, onPointerLeave, onFocus, onBlur } };
}
