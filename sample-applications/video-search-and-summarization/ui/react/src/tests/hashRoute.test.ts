// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from 'vitest';
import { formatRoute, parseHash, sanitizeRoute, shouldReplace } from '../utils/hashRoute';

const all = { summary: true, search: true, streams: true };

describe('hashRoute', () => {
  it.each([
    ['#/summaries', { page: 'summaries' }],
    ['#/summaries/abc', { page: 'summaries', id: 'abc' }],
    ['#/search/q%201', { page: 'search', id: 'q 1' }],
    ['#/search/', { page: 'search' }],
    ['#/videos', { page: 'videos' }],
    ['#/videos/streams', { page: 'streams' }],
    ['#/videos/other', { page: 'videos' }],
    ['#summaries/%E0%A4%A', { page: 'summaries', id: '%E0%A4%A' }],
    ['#/settings', { page: 'settings' }],
    ['#/settings/prompts', { page: 'settings', id: 'prompts' }],
  ])('parses %s', (hash, route) => {
    expect(parseHash(hash)).toEqual(route);
  });

  it.each(['', '#', '#/', '#/unknown', '#/unknown/1'])('ignores %j', (hash) => {
    expect(parseHash(hash)).toBeNull();
  });

  it('round-trips routes, encoding ids', () => {
    for (const hash of [
      '#/summaries',
      '#/summaries/a%2Fb',
      '#/search/q%201',
      '#/videos',
      '#/videos/streams',
      '#/settings/about',
    ]) {
      expect(formatRoute(parseHash(hash)!)).toBe(hash);
    }
  });

  it('drops pages the deployment does not serve', () => {
    expect(sanitizeRoute({ page: 'summaries', id: 'a' }, { ...all, summary: false })).toBeNull();
    expect(sanitizeRoute({ page: 'search' }, { ...all, search: false })).toBeNull();
    expect(sanitizeRoute({ page: 'streams' }, { ...all, streams: false })).toEqual({ page: 'videos' });
    expect(sanitizeRoute({ page: 'search', id: 'q' }, all)).toEqual({ page: 'search', id: 'q' });
    expect(sanitizeRoute(null, all)).toBeNull();
  });

  it('pushes history only when the user moves somewhere else', () => {
    expect(shouldReplace(null, { page: 'videos' })).toBe(true);
    // Auto-selection or a delete on the same page.
    expect(shouldReplace({ page: 'summaries' }, { page: 'summaries', id: 'a' })).toBe(true);
    expect(shouldReplace({ page: 'summaries', id: 'a' }, { page: 'summaries' })).toBe(true);
    expect(shouldReplace({ page: 'summaries', id: 'a' }, { page: 'summaries', id: 'b' })).toBe(false);
    expect(shouldReplace({ page: 'summaries', id: 'a' }, { page: 'videos' })).toBe(false);
    // Switching Settings tabs keeps a single history entry.
    expect(shouldReplace({ page: 'settings', id: 'pipeline' }, { page: 'settings', id: 'prompts' })).toBe(true);
    expect(shouldReplace({ page: 'videos' }, { page: 'settings' })).toBe(false);
  });
});
