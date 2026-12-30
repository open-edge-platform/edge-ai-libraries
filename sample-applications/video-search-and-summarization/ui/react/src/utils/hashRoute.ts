// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

/**
 * URL-hash routes for the app shell. The hash keeps deep links and browser Back
 * working under any nginx path prefix (/summary/, /search/) without server rewrites.
 *
 *   #/summaries[/<stateId>]   #/search[/<queryId>]   #/videos   #/videos/streams
 *   #/settings[/<tab>]
 */
export type RoutePage = 'summaries' | 'search' | 'videos' | 'streams' | 'settings';

export interface AppRoute {
  page: RoutePage;
  id?: string;
}

export interface RouteFeatures {
  summary: boolean;
  search: boolean;
  streams: boolean;
}

export const parseHash = (hash: string): AppRoute | null => {
  const parts = hash
    .replace(/^#\/?/, '')
    .split('/')
    .filter(Boolean)
    .map((part) => {
      try {
        return decodeURIComponent(part);
      } catch {
        return part;
      }
    });
  const [head, tail] = parts;

  switch (head) {
    case 'summaries':
    case 'search':
      return tail ? { page: head, id: tail } : { page: head };
    case 'videos':
      return { page: tail === 'streams' ? 'streams' : 'videos' };
    case 'settings':
      return tail ? { page: 'settings', id: tail } : { page: 'settings' };
    default:
      return null;
  }
};

export const formatRoute = (route: AppRoute): string => {
  switch (route.page) {
    case 'streams':
      return '#/videos/streams';
    case 'videos':
      return '#/videos';
    default:
      return route.id ? `#/${route.page}/${encodeURIComponent(route.id)}` : `#/${route.page}`;
  }
};

/** Drops routes the deployment cannot serve; a streams link falls back to the videos list. */
export const sanitizeRoute = (route: AppRoute | null, features: RouteFeatures): AppRoute | null => {
  if (!route) return null;
  if (route.page === 'summaries' && !features.summary) return null;
  if (route.page === 'search' && !features.search) return null;
  if (route.page === 'streams' && !features.streams) return { page: 'videos' };
  return route;
};

/**
 * A new history entry is only worth pushing when the user moved somewhere else.
 * Switching Settings tabs replaces the entry so Back leaves Settings.
 */
export const shouldReplace = (prev: AppRoute | null, next: AppRoute): boolean =>
  !prev || (prev.page === next.page && (next.page === 'settings' || !prev.id || !next.id));
