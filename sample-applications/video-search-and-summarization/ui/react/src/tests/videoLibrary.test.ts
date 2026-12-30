// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { configureStore } from '@reduxjs/toolkit';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  buildLibraryRows,
  isSummaryActive,
  isSummaryFailed,
  isSummaryRunning,
  completedSummaries,
  DEFAULT_FILTERS,
  filterAndSortRows,
  isFiltered,
  LibrarySort,
  LibraryStatus,
  nextCopyName,
} from '../components/Videos/videoLibrary';
import { LibraryActions, LibraryReducer } from '../redux/library/librarySlice';
import { addVideosToSearch } from '../redux/library/libraryThunks';
import { StateActionStatus, UISummaryState } from '../redux/summary/summary';
import { SummaryActions, SummaryReducers } from '../redux/summary/summarySlice';
import { Video } from '../redux/video/video';
import { RootState } from '../redux/store';
import { selectCaptioningStateIds } from '../redux/summary/videoFrameSlice';
import { videoApi } from '../redux/video/videoApi';
import { videoDelete, VideoReducers, videoUpdate } from '../redux/video/videoSlice';

vi.mock('../redux/video/videoApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../redux/video/videoApi')>();
  return {
    ...actual,
    videoApi: { ...actual.videoApi, submitSearchBatch: vi.fn(), searchBatchStatus: vi.fn() },
  };
});

vi.mock('axios', () => ({
  default: { get: vi.fn(async () => ({ data: { videos: [] } })), isAxiosError: () => false },
}));

const video = (videoId: string, extra: Partial<Video> = {}): Video => ({
  videoId,
  name: `${videoId}.mp4`,
  url: `/v/${videoId}.mp4`,
  tags: [],
  createdAt: '2026-01-01T00:00:00Z',
  updatedAt: '2026-01-01T00:00:00Z',
  ...extra,
});

const summary = (stateId: string, videoId: string, status: StateActionStatus): UISummaryState =>
  ({
    stateId,
    videoId,
    videoSummaryStatus: status,
    chunkingStatus: StateActionStatus.COMPLETE,
    videoChunkingStatus: StateActionStatus.COMPLETE,
    audioStatus: StateActionStatus.NA,
    audioTranscriptSummaryStatus: StateActionStatus.NA,
  }) as unknown as UISummaryState;

describe('isSummaryActive', () => {
  it('treats a summary waiting for an ingestion slot as active', () => {
    expect(
      isSummaryActive({
        ...summary('s', 'v', StateActionStatus.NA),
        chunkingStatus: StateActionStatus.QUEUED,
      }),
    ).toBe(true);
  });

  it('does not treat a failed summary as active', () => {
    expect(
      isSummaryActive({
        ...summary('s', 'v', StateActionStatus.ERROR),
        chunkingStatus: StateActionStatus.ERROR,
        frameSummaryStatus: { na: 0, ready: 0, inProgress: 0, complete: 0, error: 1 },
      }),
    ).toBe(false);
  });

  it('ignores captions and audio a failed request left running', () => {
    const failed = {
      ...summary('s', 'v', StateActionStatus.ERROR),
      chunkingStatus: StateActionStatus.ERROR,
      frameSummaryStatus: { na: 0, queued: 0, ready: 0, inProgress: 4, complete: 0, error: 1 },
      audioTranscriptSummaryStatus: StateActionStatus.IN_PROGRESS,
    } as UISummaryState;
    expect(isSummaryActive(failed)).toBe(false);
    expect(isSummaryRunning(failed, true)).toBe(false);
    expect(isSummaryFailed(failed)).toBe(true);
    expect(isSummaryRunning(summary('s', 'v', StateActionStatus.NA), true)).toBe(true);
  });
});

describe('buildLibraryRows', () => {
  it('marks a video busy while one of its summaries is running', () => {
    const [row] = buildLibraryRows(
      [video('a')],
      [summary('s1', 'a', StateActionStatus.COMPLETE), summary('s2', 'a', StateActionStatus.IN_PROGRESS)],
      [],
    );

    expect(row.busy).toBe('summarizing');
    expect(row.activeSummaryIds).toEqual(['s2']);
    expect(row.summaries).toHaveLength(2);
  });

  it('treats a queued (READY) summary as active, like the backend does', () => {
    const [row] = buildLibraryRows([video('a')], [summary('s1', 'a', StateActionStatus.READY)], []);

    expect(row.busy).toBe('summarizing');
  });

  it('keeps a summary active while chunk captions are pending after chunking', () => {
    const captioning = {
      ...summary('s1', 'a', StateActionStatus.NA),
      frameSummaryStatus: { complete: 1, inProgress: 0, ready: 2, na: 0 },
    };
    const [row] = buildLibraryRows([video('a')], [captioning], []);

    expect(row.busy).toBe('summarizing');
    expect(completedSummaries(row)).toBe(0);
    expect(filterAndSortRows([row], { ...DEFAULT_FILTERS, status: LibraryStatus.SUMMARIZED })).toHaveLength(0);
  });

  it('uses live caption events when the summary status has not been refreshed yet', () => {
    const stale = summary('s1', 'a', StateActionStatus.NA);
    const [idle] = buildLibraryRows([video('a')], [stale], []);
    const [live] = buildLibraryRows([video('a')], [stale], [], ['s1']);

    expect(idle.busy).toBeNull();
    expect(live.busy).toBe('summarizing');
    expect(live.activeSummaryIds).toEqual(['s1']);
  });

  it('lists only summaries with queued or running captions as captioning', () => {
    const frameSummary = (stateId: string, frameKey: string, status: StateActionStatus) => ({
      [`${stateId}#${frameKey}`]: { stateId, frameKey, status },
    });
    const root = {
      videoFrames: {
        frameSummaries: {
          ...frameSummary('s2', '1#2', StateActionStatus.IN_PROGRESS),
          ...frameSummary('s1', '1#2', StateActionStatus.COMPLETE),
          ...frameSummary('s1', '3#4', StateActionStatus.READY),
          ...frameSummary('s3', '1#2', StateActionStatus.COMPLETE),
        },
      },
    } as unknown as RootState;

    expect(selectCaptioningStateIds(root)).toEqual(['s1', 's2']);
  });

  it('marks a video busy while it is being added to search', () => {
    const [row] = buildLibraryRows([video('a')], [], ['a']);

    expect(row.busy).toBe('search');
  });

  it('strips .mp4 from the display name and falls back to the stored file name', () => {
    const [row] = buildLibraryRows(
      [video('a', { name: '', dataStore: { bucket: 'b', objectName: 'o', fileName: 'Lobby.MP4' } })],
      [],
      [],
    );

    expect(row.displayName).toBe('Lobby');
    expect(row.fileName).toBe('Lobby.MP4');
  });

  it('shows the file name instead of a generated 32-hex name from older uploads', () => {
    const dataStore = { bucket: 'b', objectName: 'o', fileName: 'dock.mp4' };
    const rows = buildLibraryRows(
      [
        video('a', { name: '15c3949039341efcec75f9f2bc8a4117', dataStore }),
        video('b', { name: 'Dock camera', dataStore }),
      ],
      [],
      [],
    );

    expect(rows.map((row) => row.displayName)).toEqual(['dock', 'Dock camera']);
  });
});

describe('searchability per deployment index', () => {
  const videos = [
    video('captions', { textEmbeddings: true }),
    video('frames', { searchEmbeddings: true }),
    video('both', { textEmbeddings: true, searchEmbeddings: true }),
  ];
  const ids = (rows: ReturnType<typeof buildLibraryRows>, status: LibraryStatus) =>
    filterAndSortRows(rows, { ...DEFAULT_FILTERS, status })
      .map((row) => row.video.videoId)
      .sort();

  it.each([
    ['frames' as const, ['both', 'frames'], ['captions']],
    ['captions' as const, ['both', 'captions'], ['frames']],
  ])('counts only embeddings in the %s index', (index, searchable, notProcessed) => {
    const rows = buildLibraryRows(videos, [], [], [], index);

    expect(ids(rows, LibraryStatus.SEARCHABLE)).toEqual(searchable);
    expect(ids(rows, LibraryStatus.NOT_PROCESSED)).toEqual(notProcessed);
    expect(rows.every((row) => !(row.searchable && row.captionSearchable))).toBe(true);
  });
});

describe('filterAndSortRows', () => {
  const rows = buildLibraryRows(
    [
      video('searchable', { searchEmbeddings: true, tags: ['lobby'], createdAt: '2026-01-03T00:00:00Z' }),
      video('summarized', { createdAt: '2026-01-02T00:00:00Z' }),
      video('running', { createdAt: '2026-01-04T00:00:00Z' }),
      video('idle', { createdAt: '2026-01-01T00:00:00Z' }),
    ],
    [summary('s1', 'summarized', StateActionStatus.COMPLETE), summary('s2', 'running', StateActionStatus.IN_PROGRESS)],
    [],
  );
  const ids = (status: LibraryStatus | null, extra = {}) =>
    filterAndSortRows(rows, { ...DEFAULT_FILTERS, status, ...extra }).map((row) => row.video.videoId);

  it.each([
    [LibraryStatus.SEARCHABLE, ['searchable']],
    // A running summary does not count as summarized yet.
    [LibraryStatus.SUMMARIZED, ['summarized']],
    [LibraryStatus.PROCESSING, ['running']],
    [LibraryStatus.NOT_PROCESSED, ['idle']],
  ])('filters by %s', (status, expected) => {
    expect(ids(status)).toEqual(expected);
  });

  it('sorts newest first by default and supports oldest and name', () => {
    expect(ids(null)).toEqual(['running', 'searchable', 'summarized', 'idle']);
    expect(ids(null, { sort: LibrarySort.OLDEST })).toEqual(['idle', 'summarized', 'searchable', 'running']);
    expect(ids(null, { sort: LibrarySort.NAME })).toEqual(['idle', 'running', 'searchable', 'summarized']);
  });

  it('combines name query and tag filters', () => {
    expect(ids(null, { query: '  SEARCH ' })).toEqual(['searchable']);
    expect(ids(null, { tag: 'lobby' })).toEqual(['searchable']);
    expect(ids(null, { tag: 'lobby', query: 'idle' })).toEqual([]);
  });

  it('does not treat a sort change as filtering', () => {
    expect(isFiltered({ ...DEFAULT_FILTERS, sort: LibrarySort.NAME })).toBe(false);
    expect(isFiltered({ ...DEFAULT_FILTERS, query: ' ' })).toBe(false);
    expect(isFiltered({ ...DEFAULT_FILTERS, status: LibraryStatus.SEARCHABLE })).toBe(true);
  });
});

describe('library slice', () => {
  it('tracks search-pending videos without duplicates', () => {
    let state = LibraryReducer(undefined, LibraryActions.markSearchPending(['a', 'b']));
    state = LibraryReducer(state, LibraryActions.markSearchPending(['b', 'c']));
    expect(state.searchPending).toEqual(['a', 'b', 'c']);

    state = LibraryReducer(state, LibraryActions.clearSearchPending(['a', 'c']));
    expect(state.searchPending).toEqual(['b']);
  });
});

describe('video slice edits', () => {
  const loaded = { videos: [video('a', { tags: ['x'] }), video('b')], status: StateActionStatus.READY };

  it('applies a successful update in place', () => {
    const updated = video('a', { name: 'Renamed', tags: ['y'] });
    const state = VideoReducers(
      loaded,
      videoUpdate.fulfilled({ video: updated, updatedEmbeddings: 0 }, 'req', { videoId: 'a', changes: {} }),
    );

    expect(state.videos[0]).toMatchObject({ name: 'Renamed', tags: ['y'] });
    expect(state.videos).toHaveLength(2);
  });

  it('removes a deleted video', () => {
    const state = VideoReducers(loaded, videoDelete.fulfilled({ videoId: 'a', deletedSummaryIds: [] }, 'req', 'a'));

    expect(state.videos.map((v) => v.videoId)).toEqual(['b']);
  });
});

describe('removeSummariesForVideo', () => {
  it('drops the video summaries and reselects a remaining one', () => {
    const initial = SummaryReducers(undefined, { type: 'init' });
    const state0 = {
      ...initial,
      summaries: {
        s1: summary('s1', 'a', StateActionStatus.COMPLETE),
        s2: summary('s2', 'b', StateActionStatus.COMPLETE),
      },
      selectedSummary: 's1',
    } as typeof initial;

    const state = SummaryReducers(state0, SummaryActions.removeSummariesForVideo('a'));

    expect(Object.keys(state.summaries)).toEqual(['s2']);
    expect(state.selectedSummary).toBe('s2');
  });
});

describe('addVideosToSearch', () => {
  const makeStore = () =>
    configureStore({ reducer: { library: LibraryReducer, videos: VideoReducers, summaries: SummaryReducers } });

  beforeEach(() => {
    vi.mocked(videoApi.submitSearchBatch).mockReset();
  });

  it('clears the busy state even when the batch request fails', async () => {
    vi.mocked(videoApi.submitSearchBatch).mockRejectedValue(new Error('down'));
    const store = makeStore();

    const result = await store.dispatch(addVideosToSearch(['a']));

    expect(result.meta.requestStatus).toBe('rejected');
    expect(store.getState().library.searchPending).toEqual([]);
  });

  it('reports per-video failures from the batch job', async () => {
    vi.mocked(videoApi.submitSearchBatch).mockResolvedValue({ job_id: 'j1' } as never);
    vi.mocked(videoApi.searchBatchStatus).mockResolvedValue({
      state: 'completed',
      items: [
        { identifier: 'a', video_id: 'a', status: 'success' },
        { identifier: 'b', video_id: 'b', status: 'error', message: 'bad file' },
      ],
    } as never);
    const store = makeStore();

    const result = await store.dispatch(addVideosToSearch(['a', 'b']));

    expect(result.payload).toEqual({ succeeded: ['a'], failed: [{ videoId: 'b', message: 'bad file' }] });
  });
});

describe('nextCopyName', () => {
  const label = (base: string, n: number) => (n === 1 ? `${base} (copy)` : `${base} (copy ${n})`);

  it('names the first copy, then numbers further copies', () => {
    expect(nextCopyName('clip', ['clip'], label)).toBe('clip (copy)');
    expect(nextCopyName('clip', ['clip', 'clip (copy)'], label)).toBe('clip (copy 2)');
  });

  it('copies of a copy number from the original instead of stacking suffixes', () => {
    const taken = ['clip', 'clip (copy)', 'clip (copy 2)'];
    expect(nextCopyName('clip (copy)', taken, label)).toBe('clip (copy 3)');
    expect(nextCopyName('clip (copy 2)', taken, label)).toBe('clip (copy 3)');
  });

  it('keeps names that only look similar', () => {
    expect(nextCopyName('copy (draft)', [], label)).toBe('copy (draft) (copy)');
  });
});
