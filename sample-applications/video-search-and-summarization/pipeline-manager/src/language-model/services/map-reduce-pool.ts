// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

/**
 * Lets a map-reduce run borrow extra LLM slots. The caller already holds one
 * slot for the whole job, so the run never waits on these: if `tryAcquire`
 * returns false the batches simply run on fewer workers. Without callbacks the
 * batches run one at a time on the caller's slot.
 */
export interface MapReduceSlots {
  tryAcquire?: () => boolean;
  release?: () => void;
}

/**
 * Runs `work` over `items` with one worker on the caller's slot plus one
 * worker per extra slot that can be acquired without blocking. Results keep
 * the input order. The first failure stops new work and is rethrown once the
 * in-flight items finish, so no borrowed slot is leaked.
 */
export async function runBatchesWithSlots<T, R>(
  items: T[],
  work: (item: T) => Promise<R>,
  slots: MapReduceSlots = {},
): Promise<R[]> {
  const results = new Array<R>(items.length);
  let next = 0;
  let failure: { error: unknown } | null = null;

  const worker = async () => {
    while (!failure && next < items.length) {
      const index = next++;
      try {
        results[index] = await work(items[index]);
      } catch (error) {
        failure ??= { error };
      }
    }
  };

  const borrowed = async () => {
    try {
      await worker();
    } finally {
      slots.release?.();
    }
  };

  const workers = [worker()];
  while (
    workers.length < items.length &&
    slots.tryAcquire &&
    slots.tryAcquire()
  ) {
    workers.push(borrowed());
  }

  await Promise.all(workers);
  if (failure) {
    throw (failure as { error: unknown }).error;
  }
  return results;
}
