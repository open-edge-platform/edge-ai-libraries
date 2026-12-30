// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

/**
 * Categorical palette shared by tag chips and grouped-result cards.
 *
 * Entry `i` of both lists is the same hue: `light` is the pastel card/group
 * background (blended with the theme background at render time) and `strong`
 * is the chip fill, dark enough for white text (WCAG AA, >= 4.5:1).
 */
export const TAG_PALETTE: ReadonlyArray<{ light: string; strong: string }> = [
  { light: '#E3F2FD', strong: '#1565C0' }, // blue
  { light: '#F3E5F5', strong: '#6A1B9A' }, // purple
  { light: '#E8F5E8', strong: '#2E7D32' }, // green
  { light: '#FFF3E0', strong: '#B33F00' }, // orange
  { light: '#FCE4EC', strong: '#AD1457' }, // pink
  { light: '#F1F8E9', strong: '#4F7A12' }, // lime
  { light: '#E0F2F1', strong: '#00695C' }, // teal
  { light: '#FFF8E1', strong: '#8A6100' }, // yellow
  { light: '#EFEBE9', strong: '#6D4C41' }, // brown
];

/** Neutral colours for results without tags; not part of the categorical cycle. */
export const UNTAGGED_COLORS = { light: '#F5F5F5', strong: '#616161' } as const;

export const tagKey = (tag: string): string => tag.trim().toLowerCase();

/** Palette slot for each tag: tags in a result set are sorted and numbered, so
 *  up to `TAG_PALETTE.length` tags never share a colour and the assignment does
 *  not shift when the results are re-sorted or refreshed. */
export const buildTagPaletteIndex = (tags: Iterable<string>): Map<string, number> => {
  const keys = Array.from(new Set(Array.from(tags, tagKey).filter((key) => key.length > 0))).sort();
  return new Map(keys.map((key, i) => [key, i]));
};

/** 32-bit FNV-1a, used only for tags outside the current result set. */
const hashString = (value: string): number => {
  let hash = 0x811c9dc5;
  for (let i = 0; i < value.length; i++) {
    hash ^= value.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193);
  }
  return hash >>> 0;
};

export const tagPaletteEntry = (tag: string, index?: ReadonlyMap<string, number>) => {
  const key = tagKey(tag);
  const slot = index?.get(key) ?? hashString(key);
  return TAG_PALETTE[slot % TAG_PALETTE.length];
};
