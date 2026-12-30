// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { FEATURE_SEARCH, FEATURE_MUX } from '../config';
import { FEATURE_STATE, FeatureMux } from './constant';

// Image search is available only in frame-embedding deployments (--search/--dual).
// The unified deployment (--unified) searches text summaries and is the only mode
// that uses the SUMMARY_SEARCH mux, so derive capability from existing flags
// rather than a dedicated one.
export const imageSearchEnabled: boolean =
  FEATURE_SEARCH === FEATURE_STATE.ON && FEATURE_MUX !== FeatureMux.SUMMARY_SEARCH;

export type SearchIndexKind = 'frames' | 'captions';

/**
 * The index this deployment's search queries: frame embeddings (`searchEmbeddings`)
 * for --search/--dual, summary-caption embeddings (`textEmbeddings`) for --unified.
 * A video is only findable when it is in that index.
 */
export const searchIndexKind = (): SearchIndexKind | null => {
  if (FEATURE_SEARCH !== FEATURE_STATE.ON) return null;
  return FEATURE_MUX === FeatureMux.SUMMARY_SEARCH ? 'captions' : 'frames';
};
