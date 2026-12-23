// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { reloadOnStaleBuild } from '../utils/staleBuild';

describe('reloadOnStaleBuild', () => {
  const reload = vi.fn();
  const original = window.location;

  beforeAll(() => {
    Object.defineProperty(window, 'location', { configurable: true, value: { ...original, reload } });
    reloadOnStaleBuild();
  });
  afterAll(() => Object.defineProperty(window, 'location', { configurable: true, value: original }));
  beforeEach(() => {
    reload.mockClear();
    sessionStorage.clear();
  });

  const fire = () => {
    const event = new Event('vite:preloadError', { cancelable: true });
    window.dispatchEvent(event);
    return event;
  };

  it('reloads once when a lazy chunk fails to load', () => {
    expect(fire().defaultPrevented).toBe(true);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('lets the error through instead of looping when it fails again right after a reload', () => {
    fire();
    const again = fire();
    expect(again.defaultPrevented).toBe(false);
    expect(reload).toHaveBeenCalledTimes(1);
  });
});
