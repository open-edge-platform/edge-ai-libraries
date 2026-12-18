// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { SearchResult } from './search';

/** Clip identity (video + timestamp), stable across re-runs; falls back to position. */
export const searchResultKey = (result: SearchResult, index: number): string => {
  const videoId = result?.metadata?.video_id;
  const timestamp = result?.metadata?.timestamp;
  if (videoId === undefined || timestamp === undefined) return `result-${index}`;
  return `${videoId}-${timestamp}`;
};

/** Keys of the clips a query shows: its top K results. */
export const visibleResultKeys = (results: SearchResult[] | undefined | null, topK: number): string[] =>
  (results ?? []).slice(0, topK).map(searchResultKey);

/** Clips that appeared in, and dropped out of, `next` compared with `previous`. */
export const diffResultKeys = (previous: string[], next: string[]): { added: string[]; removed: number } => {
  const before = new Set(previous);
  const after = new Set(next);
  return {
    added: next.filter((key) => !before.has(key)),
    removed: previous.filter((key) => !after.has(key)).length,
  };
};
