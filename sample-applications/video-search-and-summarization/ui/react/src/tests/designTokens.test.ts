// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from 'vitest';

// Component styles must use the OEP design tokens (src/styles/tokens.scss) so that
// light/dark theming and future re-branding work. This guard fails on new hex colors.
const sources = import.meta.glob('../components/**/*.{ts,tsx,scss}', {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>;

// Files whose hex colors cannot be tokens: chart.js draws on a <canvas>, which
// cannot resolve CSS variables. (The categorical tag palette lives in utils/tagPalette.ts.)
const ALLOWED_FILES = ['/RightRail/ResourceHistoryModal.tsx'];

const HEX = /#[0-9a-fA-F]{3,8}\b/;
// `var(--token, #fallback)` only applies when the token is missing, so it is allowed.
const VAR_FALLBACK = /var\(--[\w-]+,\s*#[0-9a-fA-F]{3,8}\)/g;

describe('design tokens', () => {
  it('finds component sources to scan', () => {
    expect(Object.keys(sources).length).toBeGreaterThan(20);
  });

  it('component styles use tokens instead of hard-coded hex colors', () => {
    const offenders = Object.entries(sources)
      .filter(([path]) => !ALLOWED_FILES.some((allowed) => path.endsWith(allowed)))
      .flatMap(([path, text]) =>
        text
          .split('\n')
          .map((line, i) => ({ line: line.replace(VAR_FALLBACK, ''), at: `${path}:${i + 1}` }))
          .filter(({ line }) => HEX.test(line) && !line.trimStart().startsWith('//'))
          .map(({ at, line }) => `${at}  ${line.trim()}`),
      );

    expect(offenders).toEqual([]);
  });
});
