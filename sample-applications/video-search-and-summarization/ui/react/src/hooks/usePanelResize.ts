// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { KeyboardEvent, PointerEvent, RefObject, useCallback, useRef, useState } from 'react';

/** Pointer travel (px) before a press on the edge counts as a drag rather than a click. */
export const RESIZE_DRAG_THRESHOLD_PX = 4;
/** Dragging this far (rem) below the minimum width collapses the panel instead. */
export const RESIZE_COLLAPSE_SLACK_REM = 4;
/** Arrow-key step (rem) on the focused edge. */
export const RESIZE_KEY_STEP_REM = 1;
/** How long after a drag ends its trailing click is ignored. */
const CLICK_AFTER_DRAG_MS = 300;

export interface PanelResizeOptions {
  ref: RefObject<HTMLElement | null>;
  /** Width limits in rem, so the panel keeps scaling with the root font size. */
  min: number;
  max: number;
  /** localStorage key for the chosen width. */
  storageKey: string;
  /** Which side of the layout the panel sits on; the edge being dragged is its inner border. */
  side: 'start' | 'end';
  onCollapse: () => void;
}

/** Props for the panel's edge strip while the panel is expanded. */
export interface PanelResizeEdge {
  /** Current width in rem; undefined until measured (the edge reports it once focused). */
  valueNow: number | undefined;
  min: number;
  max: number;
  onPointerDown: (e: PointerEvent<HTMLElement>) => void;
  onPointerMove: (e: PointerEvent<HTMLElement>) => void;
  onPointerUp: (e: PointerEvent<HTMLElement>) => void;
  onPointerCancel: (e: PointerEvent<HTMLElement>) => void;
  onKeyDown: (e: KeyboardEvent<HTMLElement>) => void;
  onFocus: () => void;
  /** True when the click that follows a drag must not toggle the panel. */
  consumeClick: () => boolean;
}

const clamp = (value: number, min: number, max: number) => Math.min(Math.max(value, min), max);
const round = (rem: number) => Math.round(rem * 4) / 4;

const readStored = (key: string, min: number, max: number): number | undefined => {
  try {
    const value = parseFloat(localStorage.getItem(key) ?? '');
    return Number.isFinite(value) ? clamp(value, min, max) : undefined;
  } catch {
    return undefined;
  }
};

const store = (key: string, rem: number | undefined) => {
  try {
    if (rem === undefined) localStorage.removeItem(key);
    else localStorage.setItem(key, String(rem));
  } catch {
    // Storage can be unavailable (private mode); the width then lasts for this visit.
  }
};

const rootFontPx = () => parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;

interface Drag {
  startX: number;
  startRem: number;
  /** The width before the drag, restored if the drag ends up collapsing the panel. */
  before: number | undefined;
  px: number;
  raw: number;
  moved: boolean;
}

/**
 * Lets the user drag a side panel's inner border to set its width (clamped to
 * `min`..`max` rem and remembered). A press without movement stays a click, so
 * the border keeps its collapse toggle; dragging well past the minimum collapses
 * the panel. Keyboard: arrows resize, Home/End jump to the limits, Enter collapses.
 * `width` is undefined until the user picks one, leaving the CSS default in charge.
 */
export function usePanelResize({ ref, min, max, storageKey, side, onCollapse }: PanelResizeOptions) {
  const [width, setWidth] = useState<number | undefined>(() => readStored(storageKey, min, max));
  const [resizing, setResizing] = useState(false);
  // The CSS default width, measured on demand so assistive tech can announce it.
  const [measured, setMeasured] = useState<number | undefined>(undefined);
  const drag = useRef<Drag | null>(null);
  const suppressClickUntil = useRef(0);

  const currentRem = useCallback(() => {
    if (width !== undefined) return width;
    const px = ref.current?.getBoundingClientRect().width ?? 0;
    return clamp(round(px / rootFontPx()), min, max);
  }, [width, ref, min, max]);

  const commit = useCallback(
    (rem: number) => {
      const next = clamp(round(rem), min, max);
      setWidth(next);
      store(storageKey, next);
    },
    [min, max, storageKey],
  );

  const end = (e: PointerEvent<HTMLElement>, cancelled: boolean) => {
    const d = drag.current;
    drag.current = null;
    if (e.currentTarget.hasPointerCapture?.(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
    if (!d?.moved) return;
    suppressClickUntil.current = performance.now() + CLICK_AFTER_DRAG_MS;
    setResizing(false);
    if (cancelled || d.raw < min - RESIZE_COLLAPSE_SLACK_REM) {
      setWidth(d.before);
      if (!cancelled) onCollapse();
    } else {
      commit(d.raw);
    }
  };

  const edge: PanelResizeEdge = {
    valueNow: width ?? measured,
    min,
    max,
    onPointerDown: (e) => {
      if (e.button !== 0) return;
      // Keeps the drag from selecting page text.
      e.preventDefault();
      const startRem = currentRem();
      drag.current = { startX: e.clientX, startRem, before: width, px: rootFontPx(), raw: startRem, moved: false };
      e.currentTarget.setPointerCapture?.(e.pointerId);
    },
    onPointerMove: (e) => {
      const d = drag.current;
      if (!d) return;
      const dx = (e.clientX - d.startX) * (side === 'start' ? 1 : -1);
      if (!d.moved) {
        if (Math.abs(dx) < RESIZE_DRAG_THRESHOLD_PX) return;
        d.moved = true;
        setResizing(true);
      }
      d.raw = d.startRem + dx / d.px;
      setWidth(clamp(d.raw, min, max));
    },
    onPointerUp: (e) => end(e, false),
    onPointerCancel: (e) => end(e, true),
    onKeyDown: (e) => {
      const grow = side === 'start' ? 'ArrowRight' : 'ArrowLeft';
      const shrink = side === 'start' ? 'ArrowLeft' : 'ArrowRight';
      const keys: Record<string, () => void> = {
        [grow]: () => commit(currentRem() + RESIZE_KEY_STEP_REM),
        [shrink]: () => commit(currentRem() - RESIZE_KEY_STEP_REM),
        Home: () => commit(min),
        End: () => commit(max),
        Enter: onCollapse,
      };
      const action = keys[e.key];
      if (!action) return;
      e.preventDefault();
      action();
    },
    onFocus: () => setMeasured(currentRem()),
    consumeClick: () => {
      const consumed = performance.now() < suppressClickUntil.current;
      suppressClickUntil.current = 0;
      return consumed;
    },
  };

  return { width, resizing, edge };
}
