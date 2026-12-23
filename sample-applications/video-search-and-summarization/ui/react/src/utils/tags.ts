// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

/** Comma-separated typed tags followed by picked tags, trimmed, without blanks or repeats. */
export const mergeTagInputs = (typed: string | null = '', selected: string[] = []): string[] => [
  ...new Set([...(typed ?? '').split(','), ...selected].map((tag) => tag.trim()).filter((tag) => tag.length > 0)),
];
