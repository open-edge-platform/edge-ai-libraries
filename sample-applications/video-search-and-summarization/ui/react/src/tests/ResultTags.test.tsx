// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { describe, it, expect } from 'vitest';
import { render } from '@testing-library/react';
import { normalizeTags, ResultTags, TagPaletteContext, tagColor } from '../components/Search/ResultTags';
import { buildTagPaletteIndex, TAG_PALETTE, UNTAGGED_COLORS } from '../utils/tagPalette';

const contrastWithWhite = (hex: string): number => {
  const [r, g, b] = [1, 3, 5]
    .map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 1.05 / (0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05);
};

describe('tag palette', () => {
  it('keeps white chip text legible (WCAG AA)', () => {
    [...TAG_PALETTE.map((entry) => entry.strong), UNTAGGED_COLORS.strong].forEach((color) => {
      expect(contrastWithWhite(color)).toBeGreaterThanOrEqual(4.5);
    });
  });

  it('gives every tag of a result set its own colour, independent of result order', () => {
    // These two collided under the old hash-derived colours.
    const index = buildTagPaletteIndex(['police', 'ketchup', 'ceramic', 'bolt', 'Police ']);
    const colors = ['ceramic', 'ketchup', 'bolt', 'police'].map((tag) => tagColor(tag, index));
    expect(new Set(colors).size).toBe(4);
    expect(buildTagPaletteIndex(['bolt', 'police', 'ceramic', 'ketchup'])).toEqual(index);
    expect(tagColor('POLICE', index)).toBe(tagColor('police', index));
  });

  it('falls back to a stable palette colour for tags outside the result set', () => {
    const strong = TAG_PALETTE.map((entry) => entry.strong);
    expect(strong).toContain(tagColor('parking'));
    expect(tagColor(' Parking ')).toBe(tagColor('parking'));
  });
});

describe('ResultTags', () => {
  it('colours each chip by its tag', () => {
    const { getByText } = render(<ResultTags tags={normalizeTags('car, person')} />);

    expect(getByText('car').style.backgroundColor).not.toBe('');
    expect(getByText('car').style.backgroundColor).not.toBe(getByText('person').style.backgroundColor);
  });

  it('uses the result-set palette from context', () => {
    const index = buildTagPaletteIndex(['police', 'ketchup']);
    const { getByText } = render(
      <TagPaletteContext.Provider value={index}>
        <ResultTags tags={['police', 'ketchup']} />
      </TagPaletteContext.Provider>,
    );
    const toRgb = (hex: string) => {
      const el = document.createElement('span');
      el.style.backgroundColor = hex;
      return el.style.backgroundColor;
    };
    expect(getByText('ketchup').style.backgroundColor).toBe(toRgb(TAG_PALETTE[0].strong));
    expect(getByText('police').style.backgroundColor).toBe(toRgb(TAG_PALETTE[1].strong));
  });

  it('renders nothing without tags', () => {
    const { container } = render(<ResultTags tags={[]} />);
    expect(container.firstChild).toBeNull();
  });
});
