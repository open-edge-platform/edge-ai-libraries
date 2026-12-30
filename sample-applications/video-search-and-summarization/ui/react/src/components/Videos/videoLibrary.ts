// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { StateActionStatus, UISummaryState } from '../../redux/summary/summary';
import { Video } from '../../redux/video/video';
import type { SearchIndexKind } from '../../utils/featureFlags';

export enum LibraryStatus {
  SEARCHABLE = 'searchable',
  SUMMARIZED = 'summarized',
  PROCESSING = 'processing',
  NOT_PROCESSED = 'notProcessed',
}

export enum LibrarySort {
  NEWEST = 'newest',
  OLDEST = 'oldest',
  NAME = 'name',
}

export type BusyReason = 'summarizing' | 'search' | null;

export interface LibraryRow {
  video: Video;
  displayName: string;
  fileName: string;
  /** In the frame-embedding index, which --search/--dual deployments query. */
  searchable: boolean;
  /** In the summary-caption index, which the --unified deployment queries. */
  captionSearchable: boolean;
  summaries: UISummaryState[];
  activeSummaryIds: string[];
  busy: BusyReason;
}

export interface LibraryFilters {
  query: string;
  tag: string | null;
  status: LibraryStatus | null;
  sort: LibrarySort;
}

export const DEFAULT_FILTERS: LibraryFilters = {
  query: '',
  tag: null,
  status: null,
  sort: LibrarySort.NEWEST,
};

/** Mirrors the backend's isSummaryActive, which blocks a delete or tag edit. */
export const isSummaryActive = (summary: UISummaryState): boolean => {
  // A failed request runs nothing further, whatever its parts still say.
  if (summary.chunkingStatus === StateActionStatus.ERROR) return false;
  const running = StateActionStatus.IN_PROGRESS;
  // `videoSummaryStatus` stays NA after chunking until the last chunk caption is done.
  const captions = summary.frameSummaryStatus;
  return (
    (captions?.ready ?? 0) + (captions?.inProgress ?? 0) > 0 ||
    summary.videoSummaryStatus === running ||
    summary.videoSummaryStatus === StateActionStatus.READY ||
    summary.chunkingStatus === running ||
    summary.chunkingStatus === StateActionStatus.QUEUED ||
    summary.videoChunkingStatus === running ||
    summary.audioStatus === running ||
    summary.audioTranscriptSummaryStatus === running
  );
};

/** Active per the backend, or with chunk captions still running in this client's view. */
export const isSummaryRunning = (summary: UISummaryState, captioning: boolean): boolean =>
  isSummaryActive(summary) || (captioning && summary.chunkingStatus !== StateActionStatus.ERROR);

/** Ingestion or the final summary failed. */
export const isSummaryFailed = (summary: UISummaryState): boolean =>
  summary.chunkingStatus === StateActionStatus.ERROR || summary.videoSummaryStatus === StateActionStatus.ERROR;

export const videoFileName = (video: Video): string => video.dataStore?.fileName || video.name || video.videoId;

// Older pipeline-manager builds stored multer's random 32-hex file name as the video name.
const GENERATED_NAME = /^[0-9a-f]{32}$/i;

export const videoDisplayName = (video: Video): string => {
  const name = video.name && !(GENERATED_NAME.test(video.name) && video.dataStore?.fileName) ? video.name : '';
  return (name || videoFileName(video)).replace(/\.mp4$/i, '');
};

/**
 * `captioningStateIds` lists summaries with queued or running chunk captions, from
 * the live frame-summary events; the summary list only refreshes on status changes.
 * `searchIndex` is the index this deployment searches; embeddings in the other one
 * (left from a different mode) don't make a video findable.
 */
export const buildLibraryRows = (
  videos: Video[],
  summaries: UISummaryState[],
  searchPending: string[],
  captioningStateIds: readonly string[] = [],
  searchIndex: SearchIndexKind | null = 'frames',
): LibraryRow[] => {
  const captioning = new Set(captioningStateIds);
  const byVideo = new Map<string, UISummaryState[]>();
  for (const summary of summaries) {
    if (!summary.videoId) continue;
    const list = byVideo.get(summary.videoId) ?? [];
    list.push(summary);
    byVideo.set(summary.videoId, list);
  }
  const pending = new Set(searchPending);

  return videos.map((video) => {
    const own = byVideo.get(video.videoId) ?? [];
    const activeSummaryIds = own
      .filter((summary) => isSummaryRunning(summary, captioning.has(summary.stateId)))
      .map((summary) => summary.stateId);
    let busy: BusyReason = null;
    if (activeSummaryIds.length > 0) busy = 'summarizing';
    else if (pending.has(video.videoId)) busy = 'search';
    return {
      video,
      displayName: videoDisplayName(video),
      fileName: videoFileName(video),
      searchable: searchIndex === 'frames' && !!video.searchEmbeddings,
      captionSearchable: searchIndex === 'captions' && !!video.textEmbeddings,
      summaries: own,
      activeSummaryIds,
      busy,
    };
  });
};

/**
 * Label for a video with nothing done to it. A single-feature UI names the one step
 * it offers, so a video summarized elsewhere isn't called "not processed" in search.
 */
const escapeRegExp = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/**
 * Name for a duplicate: "clip (copy)", then "clip (copy 2)", "clip (copy 3)"…
 * Copying a copy numbers from the original name instead of stacking suffixes.
 * `label(base, n)` renders the localized form; n = 1 is the unnumbered one.
 */
export const nextCopyName = (
  name: string,
  taken: Iterable<string>,
  label: (base: string, n: number) => string,
): string => {
  const MARK = '\u0000';
  const SAMPLE_N = 987654321;
  const patterns = [label(MARK, 1), label(MARK, SAMPLE_N)]
    .filter((text) => text.includes(MARK))
    .map(
      (text) =>
        new RegExp(
          '^' + escapeRegExp(text).replace(escapeRegExp(MARK), '(.+)').replace(String(SAMPLE_N), '\\d+') + '$',
        ),
    );
  const base = patterns.reduce((current, pattern) => current.match(pattern)?.[1] ?? current, name);

  const used = new Set(taken);
  let n = 1;
  while (used.has(label(base, n)) && n < 10000) n += 1;
  return label(base, n);
};

export const notProcessedKey = (hasSearch: boolean, hasSummary: boolean): string =>
  hasSearch && !hasSummary
    ? 'libStatusNotSearchable'
    : hasSummary && !hasSearch
      ? 'libStatusNotSummarized'
      : 'libStatusNotProcessed';

/** Summaries that are no longer running. */
export const completedSummaries = (row: LibraryRow): number => row.summaries.length - row.activeSummaryIds.length;

const matchesStatus = (row: LibraryRow, status: LibraryStatus | null): boolean => {
  switch (status) {
    case null:
      return true;
    case LibraryStatus.SEARCHABLE:
      return row.searchable || row.captionSearchable;
    case LibraryStatus.SUMMARIZED:
      return completedSummaries(row) > 0;
    case LibraryStatus.PROCESSING:
      return row.busy !== null;
    case LibraryStatus.NOT_PROCESSED:
      return !row.searchable && !row.captionSearchable && completedSummaries(row) === 0 && row.busy === null;
  }
};

const timeOf = (value: string) => {
  const time = Date.parse(value);
  return Number.isNaN(time) ? 0 : time;
};

export const filterAndSortRows = (rows: LibraryRow[], filters: LibraryFilters): LibraryRow[] => {
  const query = filters.query.trim().toLowerCase();
  const filtered = rows.filter(
    (row) =>
      (!query || row.displayName.toLowerCase().includes(query) || row.fileName.toLowerCase().includes(query)) &&
      (!filters.tag || (row.video.tags ?? []).includes(filters.tag)) &&
      matchesStatus(row, filters.status),
  );

  const sorted = [...filtered];
  switch (filters.sort) {
    case LibrarySort.NEWEST:
      sorted.sort((a, b) => timeOf(b.video.createdAt) - timeOf(a.video.createdAt));
      break;
    case LibrarySort.OLDEST:
      sorted.sort((a, b) => timeOf(a.video.createdAt) - timeOf(b.video.createdAt));
      break;
    case LibrarySort.NAME:
      sorted.sort((a, b) => a.displayName.localeCompare(b.displayName));
      break;
  }
  return sorted;
};

export const isFiltered = (filters: LibraryFilters): boolean =>
  filters.query.trim() !== '' || filters.tag !== null || filters.status !== null;

export const formatDate = (value?: string): string => {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleDateString();
};

export const formatDateTime = (value?: string): string => {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString();
};

/** Saves the video through a temporary link so the browser keeps the file name. */
export const downloadVideo = (url: string, fileName: string) => {
  const link = document.createElement('a');
  link.href = url;
  link.download = fileName;
  link.rel = 'noopener';
  document.body.appendChild(link);
  link.click();
  link.remove();
};
