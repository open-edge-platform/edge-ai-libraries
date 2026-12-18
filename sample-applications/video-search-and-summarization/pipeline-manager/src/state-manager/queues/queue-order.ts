// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { State, StateActionStatus } from '../models/state.model';

const RETRY_BASE_MS = 2_000;
const RETRY_MAX_MS = 60_000;

/** Sort key for "who asked first": the summary request's creation time. */
export function requestOrder(state: Pick<State, 'createdAt'> | undefined) {
  const order = state ? Date.parse(state.createdAt) : NaN;
  return Number.isFinite(order) ? order : Number.MAX_SAFE_INTEGER;
}

/** Exponential backoff for the n-th retry (1-based): 2s, 4s, 8s ... 60s. */
export function retryDelayMs(attempt: number) {
  return Math.min(RETRY_BASE_MS * 2 ** Math.max(0, attempt - 1), RETRY_MAX_MS);
}

/** Ingestion failed, so no further caption or summary work should start. */
export function isIngestionFailed(state: State | undefined) {
  return state?.status.chunking === StateActionStatus.ERROR;
}

/**
 * Caption windows as [start, end) indexes into the frames sorted by id.
 *
 * Windows advance by `multiFrame - frameOverlap`; the first one is capped at
 * `samplingFrame` so it never spans past the first chunk. When `final` is
 * false only windows whose frames have all arrived are returned, which yields
 * the same windows (and queue keys) the final pass would produce for them.
 */
export function computeCaptionWindows(
  frameCount: number,
  multiFrame: number,
  frameOverlap: number,
  samplingFrame: number,
  final: boolean,
): Array<[number, number]> {
  const windows: Array<[number, number]> = [];
  const step = Math.max(1, multiFrame - frameOverlap);

  let windowLeft = 0;
  let windowRight = Math.min(multiFrame, samplingFrame);

  while (windowLeft < frameCount) {
    if (!final && windowRight > frameCount) {
      break;
    }

    const start = Math.max(0, windowLeft - frameOverlap);
    const end = Math.min(windowRight, frameCount);
    if (end > start) {
      windows.push([start, end]);
    }

    windowLeft += step;
    windowRight += step;
  }

  return windows;
}
