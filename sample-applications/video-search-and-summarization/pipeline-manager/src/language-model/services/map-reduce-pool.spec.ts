// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { runBatchesWithSlots } from './map-reduce-pool';

describe('runBatchesWithSlots', () => {
  const deferred = () => {
    let resolve!: (value: string) => void;
    let reject!: (error: unknown) => void;
    const promise = new Promise<string>((res, rej) => {
      resolve = res;
      reject = rej;
    });
    return { promise, resolve, reject };
  };

  it('runs one item at a time without extra slots', async () => {
    let inFlight = 0;
    let peak = 0;
    const results = await runBatchesWithSlots([1, 2, 3], async (n) => {
      peak = Math.max(peak, ++inFlight);
      await Promise.resolve();
      inFlight--;
      return n * 10;
    });

    expect(results).toEqual([10, 20, 30]);
    expect(peak).toBe(1);
  });

  it('borrows free slots, keeps input order and releases every slot', async () => {
    let free = 2;
    const slots = {
      tryAcquire: jest.fn(() => (free > 0 ? (free--, true) : false)),
      release: jest.fn(() => free++),
    };
    const pending = [deferred(), deferred(), deferred(), deferred()];
    const started: number[] = [];

    const run = runBatchesWithSlots(
      [0, 1, 2, 3],
      (i) => {
        started.push(i);
        return pending[i].promise;
      },
      slots,
    );

    // The caller's slot plus the two borrowed ones.
    expect(started).toEqual([0, 1, 2]);
    pending[2].resolve('c');
    pending[0].resolve('a');
    pending[1].resolve('b');
    await Promise.resolve();
    pending[3].resolve('d');

    await expect(run).resolves.toEqual(['a', 'b', 'c', 'd']);
    expect(slots.release).toHaveBeenCalledTimes(2);
    expect(free).toBe(2);
  });

  it('never borrows more workers than there are items', async () => {
    const slots = { tryAcquire: jest.fn(() => true), release: jest.fn() };

    await runBatchesWithSlots(['only'], async (x) => x, slots);

    expect(slots.tryAcquire).not.toHaveBeenCalled();
  });

  it('stops on the first failure and still releases borrowed slots', async () => {
    const slots = {
      tryAcquire: jest.fn().mockReturnValueOnce(true).mockReturnValue(false),
      release: jest.fn(),
    };
    const work = jest.fn(async (n: number) => {
      if (n === 0) throw new Error('boom');
      return n;
    });

    await expect(
      runBatchesWithSlots([0, 1, 2, 3], work, slots),
    ).rejects.toThrow('boom');

    expect(slots.release).toHaveBeenCalledTimes(1);
    expect(work.mock.calls.length).toBeLessThan(4);
  });
});
