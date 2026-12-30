// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { StateActionStatus } from '../models/state.model';
import {
  computeCaptionWindows,
  isIngestionFailed,
  requestOrder,
  retryDelayMs,
} from './queue-order';

describe('queue-order', () => {
  describe('requestOrder', () => {
    it('orders by creation time', () => {
      expect(requestOrder({ createdAt: '2026-01-01T00:00:00.000Z' })).toBe(
        Date.parse('2026-01-01T00:00:00.000Z'),
      );
    });

    it.each([undefined, { createdAt: 'not a date' }])(
      'puts a missing or invalid creation time last (%p)',
      (state) => {
        expect(requestOrder(state as any)).toBe(Number.MAX_SAFE_INTEGER);
      },
    );
  });

  it('backs off exponentially up to a cap', () => {
    expect([1, 2, 3, 4, 10].map(retryDelayMs)).toEqual([
      2_000, 4_000, 8_000, 16_000, 60_000,
    ]);
  });

  it('detects failed ingestion', () => {
    expect(
      isIngestionFailed({
        status: { chunking: StateActionStatus.ERROR },
      } as any),
    ).toBe(true);
    expect(
      isIngestionFailed({
        status: { chunking: StateActionStatus.IN_PROGRESS },
      } as any),
    ).toBe(false);
    expect(isIngestionFailed(undefined)).toBe(false);
  });

  describe('computeCaptionWindows', () => {
    it('produces overlapping windows over all frames when final', () => {
      expect(computeCaptionWindows(6, 3, 1, 6, true)).toEqual([
        [0, 3],
        [1, 5],
        [3, 6],
      ]);
    });

    it('returns only complete windows while frames are still arriving', () => {
      expect(computeCaptionWindows(5, 3, 1, 6, false)).toEqual([
        [0, 3],
        [1, 5],
      ]);
      expect(computeCaptionWindows(2, 3, 1, 6, false)).toEqual([]);
    });

    it('progressive windows are a prefix of the final windows', () => {
      const final = computeCaptionWindows(20, 4, 1, 8, true);
      for (let n = 0; n <= 20; n++) {
        const partial = computeCaptionWindows(n, 4, 1, 8, false);
        expect(final.slice(0, partial.length)).toEqual(partial);
      }
    });

    it('terminates and covers every frame when the overlap is not smaller than the window', () => {
      const windows = computeCaptionWindows(5, 2, 2, 2, true);
      expect(windows.length).toBeLessThanOrEqual(5);
      expect(windows[windows.length - 1][1]).toBe(5);
    });
  });
});
