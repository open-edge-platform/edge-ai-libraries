// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../config', () => ({ FEATURE_METRICS: 'FEATURE_OFF' }));

describe('useSystemMetrics without Metrics Manager', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('reports metrics as unavailable without probing the absent service', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch');
    const { useSystemMetrics } = await import('../hooks/useSystemMetrics');

    const { result } = renderHook(() => useSystemMetrics());

    expect(result.current.checked).toBe(true);
    expect(result.current.available).toBe(false);
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});
