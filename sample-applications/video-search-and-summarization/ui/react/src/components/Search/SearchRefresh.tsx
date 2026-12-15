// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { FC, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { InlineLoading } from '@carbon/react';
import { useAppSelector } from '../../redux/store';
import { SearchSelector } from '../../redux/search/searchSlice';
import { SearchQueryUI } from '../../redux/search/search';

/** How long "Results updated" stays up after a refresh lands. */
export const REFRESH_DONE_VISIBLE_MS = 6000;
const JUST_NOW_MS = 45_000;

const useNow = (intervalMs: number) => {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), intervalMs);
    return () => window.clearInterval(id);
  }, [intervalMs]);
  return now;
};

const parseTime = (value?: string | null) => {
  const at = value ? Date.parse(value) : NaN;
  return Number.isFinite(at) ? at : undefined;
};

/** When the results were last computed: the newest of this session's refresh and the server's stamps. */
const lastUpdatedAt = (query: SearchQueryUI): number | undefined => {
  const stamps = [query.refreshedAt, parseTime(query.lastRefreshedAt), parseTime(query.updatedAt)].filter(
    (at): at is number => at !== undefined,
  );
  return stamps.length > 0 ? Math.max(...stamps) : undefined;
};

const relativeTime = (elapsedMs: number, locale: string): string => {
  const format = new Intl.RelativeTimeFormat(locale, { numeric: 'auto' });
  const minutes = Math.max(1, Math.round(elapsedMs / 60_000));
  if (minutes < 60) return format.format(-minutes, 'minute');
  const hours = Math.round(minutes / 60);
  if (hours < 24) return format.format(-hours, 'hour');
  return format.format(-Math.round(hours / 24), 'day');
};

/**
 * Results header status: a spinner while the open query re-runs, then what the
 * refresh changed for a few seconds, then how long ago the results were updated.
 */
export const SearchRefreshStatus: FC<{ query: SearchQueryUI; busy: boolean }> = ({ query, busy }) => {
  const { t, i18n } = useTranslation();
  const locale = i18n?.language;
  const updatedAt = lastUpdatedAt(query);
  // This small component re-renders each second; the rest of the header does not.
  const now = useNow(1000);
  const elapsed = updatedAt === undefined ? undefined : now - updatedAt;
  const done = !busy && query.refreshedAt !== undefined && now - query.refreshedAt < REFRESH_DONE_VISIBLE_MS;

  if (busy || done) {
    const { added = 0, removed = 0 } = query.refreshDelta ?? {};
    const changes = [
      added > 0 ? t('searchRefreshNew', { count: added }) : null,
      removed > 0 ? t('searchRefreshRemoved', { count: removed }) : null,
    ].filter(Boolean);
    const summary = [t('searchRefreshDone'), ...(changes.length > 0 ? changes : [t('searchRefreshNoChange')])].join(
      ' · ',
    );
    return (
      <span className='vss-refresh' data-testid={busy ? 'search-refreshing-indicator' : 'search-refresh-done'}>
        <InlineLoading
          status={busy ? 'active' : 'finished'}
          description={busy ? t('searchUpdating') : summary}
          aria-live='polite'
        />
      </span>
    );
  }

  if (updatedAt === undefined || elapsed === undefined) return null;
  return (
    <span
      className='vss-refresh vss-refresh__stamp'
      data-testid='search-updated-at'
      title={new Date(updatedAt).toLocaleString(locale)}
    >
      {elapsed < JUST_NOW_MS
        ? t('searchUpdatedJustNow')
        : t('searchUpdatedAgo', { when: relativeTime(elapsed, locale) })}
    </span>
  );
};

/** Marks a clip the last refresh of the open query added. */
export const NewResultBadge: FC<{ resultKey: string }> = ({ resultKey }) => {
  const { t } = useTranslation();
  const isNew = useAppSelector((state) =>
    Boolean(SearchSelector(state).selectedQuery?.newResultKeys?.includes(resultKey)),
  );
  return isNew ? (
    <span className='vss-new-badge' data-testid='search-result-new'>
      {t('searchNewResult')}
    </span>
  ) : null;
};
