// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { RefObject, useEffect, useState } from 'react';

export interface UseInViewOptions {
  /** Grow the viewport so media starts loading just before it scrolls in. */
  rootMargin?: string;
  /** Stay true after the first sighting instead of tracking every exit. */
  once?: boolean;
}

/**
 * Whether the element is on (or near) screen. Browsers suspend and reload idle
 * `<video>` players, so pages that keep many off-screen players mounted keep
 * refetching them; callers mount their player only while this is true.
 * Without IntersectionObserver the element counts as visible.
 */
export const useInView = (
  ref: RefObject<Element | null>,
  { rootMargin = '200px', once = false }: UseInViewOptions = {},
): boolean => {
  const [inView, setInView] = useState(() => typeof IntersectionObserver === 'undefined');

  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === 'undefined') return undefined;

    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries.some((entry) => entry.isIntersecting);
        if (visible && once) observer.disconnect();
        if (visible || !once) setInView(visible);
      },
      { rootMargin },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [ref, rootMargin, once]);

  return inView;
};
