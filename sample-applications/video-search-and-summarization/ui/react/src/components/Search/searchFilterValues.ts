// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { WEAK_MATCH_PEAK_THRESHOLD } from './ScoreDisplay';

/** Most results a search can show; matches the backend's default AGGREGATION_MAX_RESULTS. */
export const SEARCH_OUTPUT_COUNT_MAX = 20;

export const formatMinPeakScore = (value: number) => String(Math.round(value * 1000) / 1000);

/** Value the score filter starts at when switched on: the deployment default if set, else 0.2. */
export const minPeakScoreOnValue = (defaultValue?: number | null) =>
  defaultValue && defaultValue > 0 ? defaultValue : WEAK_MATCH_PEAK_THRESHOLD;

/** A score above 0 and up to 1 with at most three decimals, e.g. "0.333" or ".5". */
export const parseScoreText = (text: string): number | null => {
  const trimmed = text.trim();
  if (!/^(0|1)?(\.\d{0,3})?$/.test(trimmed) || trimmed === '' || trimmed === '.') return null;
  const score = Number(trimmed);
  return score > 0 && score <= 1 ? score : null;
};
