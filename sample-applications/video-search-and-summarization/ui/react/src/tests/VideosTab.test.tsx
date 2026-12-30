// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { configureStore } from '@reduxjs/toolkit';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { Provider } from 'react-redux';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import DeleteVideosModal from '../components/Videos/DeleteVideosModal';
import { buildLibraryRows } from '../components/Videos/videoLibrary';
import { VideosHeaderSlot } from '../components/Videos/headerSlot';
import VideosTab from '../components/Videos/VideosTab';
import { LibraryReducer } from '../redux/library/librarySlice';
import notificationReducer from '../redux/notification/notificationSlice';
import { SearchReducers } from '../redux/search/searchSlice';
import { StateActionStatus, UISummaryState } from '../redux/summary/summary';
import { SummaryReducers } from '../redux/summary/summarySlice';
import { VideoFrameReducer } from '../redux/summary/videoFrameSlice';
import { UIReducer } from '../redux/ui/ui.slice';
import { Video } from '../redux/video/video';
import { videoApi } from '../redux/video/videoApi';
import { VideoReducers } from '../redux/video/videoSlice';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, options?: Record<string, unknown>) =>
      options && 'count' in options ? `${key}:${options.count}` : key,
  }),
}));

vi.mock('../socket', () => ({
  socket: { emit: vi.fn(), on: vi.fn(), off: vi.fn(), connected: true },
}));

const flags = vi.hoisted(() => ({
  FEATURE_SEARCH: 'FEATURE_ON',
  FEATURE_SUMMARY: 'FEATURE_ON',
  FEATURE_CAMERA_CONFIG: 'FEATURE_OFF',
  FEATURE_MUX: 'ATOMIC',
}));

vi.mock('../config', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../config')>();
  return {
    ...actual,
    get FEATURE_SEARCH() {
      return flags.FEATURE_SEARCH;
    },
    get FEATURE_SUMMARY() {
      return flags.FEATURE_SUMMARY;
    },
    get FEATURE_CAMERA_CONFIG() {
      return flags.FEATURE_CAMERA_CONFIG;
    },
    get FEATURE_MUX() {
      return flags.FEATURE_MUX;
    },
  };
});

const library = vi.hoisted(() => ({ videos: [] as unknown[] }));

vi.mock('axios', () => ({
  default: {
    get: vi.fn(async (url: string) => ({ data: url.endsWith('/videos') ? { videos: library.videos } : [] })),
    post: vi.fn(async () => ({ data: {} })),
    isAxiosError: () => false,
  },
}));

vi.mock('../redux/video/videoApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../redux/video/videoApi')>();
  return { ...actual, videoApi: { ...actual.videoApi, remove: vi.fn(), copy: vi.fn(), update: vi.fn() } };
});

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
    title: `Summary ${stateId}`,
    videoSummaryStatus: status,
    chunkingStatus: StateActionStatus.COMPLETE,
    videoChunkingStatus: StateActionStatus.COMPLETE,
    audioStatus: StateActionStatus.NA,
    audioTranscriptSummaryStatus: StateActionStatus.NA,
  }) as unknown as UISummaryState;

const makeStore = (summaries: UISummaryState[] = []) =>
  configureStore({
    reducer: {
      videos: VideoReducers,
      summaries: SummaryReducers,
      videoFrames: VideoFrameReducer,
      search: SearchReducers,
      library: LibraryReducer,
      ui: UIReducer,
      notifications: notificationReducer,
    },
    preloadedState: {
      summaries: {
        ...SummaryReducers(undefined, { type: 'init' }),
        summaries: Object.fromEntries(summaries.map((s) => [s.stateId, s])),
      },
    },
  });

beforeEach(() => {
  flags.FEATURE_SEARCH = 'FEATURE_ON';
  flags.FEATURE_SUMMARY = 'FEATURE_ON';
  flags.FEATURE_CAMERA_CONFIG = 'FEATURE_OFF';
  flags.FEATURE_MUX = 'ATOMIC';
  library.videos = [video('lobby', { tags: ['entrance'] }), video('dock')];
  vi.mocked(videoApi.remove).mockReset();
  vi.mocked(videoApi.copy).mockReset().mockResolvedValue({ videoId: 'lobby-copy' });
  vi.mocked(videoApi.update)
    .mockReset()
    .mockResolvedValue({ video: video('lobby-copy'), updatedEmbeddings: 0 });
});

describe('VideosTab', () => {
  const renderTab = () =>
    render(
      <Provider store={makeStore()}>
        <VideosTab />
      </Provider>,
    );

  it('replaces a failed library thumbnail with a preview message', async () => {
    renderTab();
    const table = await screen.findByTestId('videos-table');
    const preview = table.querySelector('video')!;
    fireEvent.error(preview);

    expect(preview).not.toBeInTheDocument();
    expect(within(table).getByText('videoPreviewUnavailable')).toBeInTheDocument();
  });

  it('loads the library and filters by name, with a way back', async () => {
    renderTab();
    const table = await screen.findByTestId('videos-table');
    expect(within(table).getByText('lobby')).toBeTruthy();
    expect(within(table).getByText('dock')).toBeTruthy();

    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'nothing-like-this' } });
    expect(await screen.findByTestId('videos-no-match')).toBeTruthy();

    fireEvent.click(screen.getAllByText('libClearFilters')[0]);
    expect(await screen.findByTestId('videos-table')).toBeTruthy();
  });

  it('shows the empty state when there are no videos', async () => {
    library.videos = [];
    renderTab();

    expect(await screen.findByTestId('videos-empty')).toBeTruthy();
  });

  it.each([
    ['FEATURE_ON', 'FEATURE_ON', true],
    ['FEATURE_ON', 'FEATURE_OFF', false],
    // Watched folders only feed the search index.
    ['FEATURE_OFF', 'FEATURE_ON', false],
  ])('search=%s camera=%s shows Camera folders: %s', async (search, camera, shown) => {
    flags.FEATURE_SEARCH = search;
    flags.FEATURE_CAMERA_CONFIG = camera;
    renderTab();
    await screen.findByTestId('videos-table');

    expect(screen.queryByRole('button', { name: 'libCameraFolders' }) !== null).toBe(shown);
    expect(screen.getByTestId('upload-videos-button')).toBeTruthy();
  });

  it('renders primary actions in the page header slot when one is provided', async () => {
    const slot = document.createElement('div');
    document.body.appendChild(slot);
    render(
      <Provider store={makeStore()}>
        <VideosHeaderSlot.Provider value={slot}>
          <VideosTab />
        </VideosHeaderSlot.Provider>
      </Provider>,
    );
    await screen.findByTestId('videos-table');

    expect(within(slot).getByTestId('upload-videos-button')).toBeTruthy();
    expect(screen.getAllByTestId('upload-videos-button')).toHaveLength(1);
    slot.remove();
  });

  it('names a duplicated video as a copy', async () => {
    renderTab();
    await screen.findByTestId('videos-table');

    fireEvent.click(screen.getAllByRole('button', { name: 'libRowActions' })[0]);
    fireEvent.click(await screen.findByText('libActionDuplicate'));

    await waitFor(() => expect(videoApi.update).toHaveBeenCalledWith('lobby-copy', { name: 'libCopyName' }));
    expect(videoApi.copy).toHaveBeenCalledWith('lobby');
  });

  it('shows the bulk bar once a row is selected', async () => {
    renderTab();
    await screen.findByTestId('videos-table');
    expect(screen.queryByText('libSelected:1')).toBeNull();

    fireEvent.click(screen.getAllByLabelText('libSelectVideo')[0]);

    expect(screen.getAllByText('libSelected:1').length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: 'libActionAddToSearch' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'libActionSummarize' })).toBeTruthy();
  });

  it('hides search-only bulk actions in summary-only mode', async () => {
    flags.FEATURE_SEARCH = 'FEATURE_OFF';
    renderTab();
    await screen.findByTestId('videos-table');

    fireEvent.click(screen.getAllByLabelText('libSelectVideo')[0]);

    expect(screen.queryByRole('button', { name: 'libActionAddToSearch' })).toBeNull();
  });

  it('marks caption-indexed videos searchable and offers no frame add-to-search in unified mode', async () => {
    flags.FEATURE_MUX = 'SUMMARY_SEARCH';
    library.videos = [video('lobby', { textEmbeddings: true }), video('dock', { searchEmbeddings: true })];
    renderTab();
    const table = await screen.findByTestId('videos-table');

    const lobby = within(table).getByText('lobby').closest('tr')!;
    const dock = within(table).getByText('dock').closest('tr')!;
    expect(within(lobby).getByText('libStatusCaptionSearch')).toBeTruthy();
    expect(within(dock).queryByText('libStatusSearchable')).toBeNull();
    expect(within(dock).getByText('libStatusNotProcessed')).toBeTruthy();

    fireEvent.click(screen.getAllByLabelText('libSelectVideo')[0]);
    expect(screen.queryByRole('button', { name: 'libActionAddToSearch' })).toBeNull();
  });
});

describe('DeleteVideosModal', () => {
  const rowsFor = (videos: Video[], summaries: UISummaryState[]) => buildLibraryRows(videos, summaries, []);

  it('blocks the delete when every selected video is busy', () => {
    const summaries = [summary('s1', 'a', StateActionStatus.IN_PROGRESS)];
    render(
      <Provider store={makeStore(summaries)}>
        <DeleteVideosModal rows={rowsFor([video('a')], summaries)} onClose={vi.fn()} />
      </Provider>,
    );

    expect(screen.getByText('libDeleteBlockedSummary')).toBeTruthy();
    expect(videoApi.remove).not.toHaveBeenCalled();
  });

  it('skips busy videos in a bulk delete and lists the summaries it removes', async () => {
    vi.mocked(videoApi.remove).mockResolvedValue({ videoId: 'a', deletedSummaryIds: ['s1'] });
    const summaries = [
      summary('s1', 'a', StateActionStatus.COMPLETE),
      summary('s2', 'b', StateActionStatus.IN_PROGRESS),
    ];
    const store = makeStore(summaries);
    const onDeleted = vi.fn();
    const onClose = vi.fn();
    render(
      <Provider store={store}>
        <DeleteVideosModal
          rows={rowsFor([video('a'), video('b')], summaries)}
          onClose={onClose}
          onDeleted={onDeleted}
        />
      </Provider>,
    );

    expect(screen.getByText('libDeleteSkipped:1')).toBeTruthy();
    expect(screen.getByText('Summary s1')).toBeTruthy();
    expect(screen.queryByText('Summary s2')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'libDeleteButtonMany:1' }));

    await waitFor(() => expect(onDeleted).toHaveBeenCalledWith(['a']));
    expect(videoApi.remove).toHaveBeenCalledTimes(1);
    expect(videoApi.remove).toHaveBeenCalledWith('a');
    expect(Object.keys(store.getState().summaries.summaries)).toEqual(['s2']);
    expect(onClose).toHaveBeenCalled();
  });

  it('keeps a single-video dialog open with the server error', async () => {
    vi.mocked(videoApi.remove).mockRejectedValue(new Error('Video is being summarized'));
    const onClose = vi.fn();
    render(
      <Provider store={makeStore()}>
        <DeleteVideosModal rows={rowsFor([video('a')], [])} onClose={onClose} />
      </Provider>,
    );

    fireEvent.click(screen.getByRole('button', { name: 'libDeleteButton' }));

    expect(await screen.findByText('Video is being summarized')).toBeTruthy();
    expect(onClose).not.toHaveBeenCalled();
  });
});
