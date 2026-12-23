// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { configureStore } from '@reduxjs/toolkit';
import { render, screen, waitFor } from '@testing-library/react';
import { ReactNode } from 'react';
import { Provider } from 'react-redux';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import LiveStreamsTab from '../components/LiveStreams/LiveStreamsTab';
import { LiveStream, LiveStreamState } from '../redux/streams/streams';
import { StreamsActions, StreamsReducers } from '../redux/streams/streamsSlice';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const socketMock = {
  emit: vi.fn(),
  on: vi.fn(),
  off: vi.fn(),
  connected: true,
};
vi.mock('../socket', () => ({
  socket: {
    emit: (...args: unknown[]) => socketMock.emit(...args),
    on: (...args: unknown[]) => socketMock.on(...args),
    off: (...args: unknown[]) => socketMock.off(...args),
    get connected() {
      return socketMock.connected;
    },
  },
}));

vi.mock('../components/Notification/notify', () => ({
  NotificationSeverity: { SUCCESS: 'success', ERROR: 'error' },
  notify: vi.fn(),
}));

const mockList = vi.fn();
vi.mock('../redux/streams/streamsApi', () => ({
  streamsApi: {
    list: (...args: unknown[]) => mockList(...args),
    createStream: vi.fn(),
    updateStream: vi.fn(),
    deleteStream: vi.fn(),
    setState: vi.fn(),
  },
  streamErrorMessage: (_error: unknown, fallback: string) => fallback,
}));

vi.mock('../config', () => ({
  APP_URL: 'http://localhost:3000',
  ASSETS_ENDPOINT: '',
  SOCKET_APPEND: 'CONFIG_OFF',
  FEATURE_SUMMARY: 'FEATURE_OFF',
  FEATURE_SEARCH: 'FEATURE_ON',
  FEATURE_MUX: 'ATOMIC',
  FEATURE_CAMERA_CONFIG: 'FEATURE_OFF',
  FEATURE_LIVE_STREAMS: 'FEATURE_ON',
  NVR_API_BASE: '',
}));

const makeStream = (overrides: Partial<LiveStream> = {}): LiveStream => ({
  stream_id: 'stream-1',
  stream_url: 'rtsp://cam-1:554/live',
  stream_name: 'lobby-cam',
  state: LiveStreamState.RUNNING,
  frame_interval: 15,
  enable_object_detection: false,
  tags: ['lobby'],
  stats: {
    frames_processed: 10,
    embeddings_created: 2,
    segments_stored: 0,
    frames_stored: 0,
    reconnect_count: 0,
  },
  ...overrides,
});

const makeStore = () => configureStore({ reducer: { streams: StreamsReducers } });

const wrap = (node: ReactNode, store = makeStore()) => ({
  store,
  ...render(<Provider store={store}>{node}</Provider>),
});

beforeEach(() => {
  vi.clearAllMocks();
  socketMock.connected = true;
  mockList.mockResolvedValue({ count: 0, streams: [] });
});

afterEach(() => {
  vi.useRealTimers();
});

describe('LiveStreamsTab', () => {
  it('subscribes to the streams room and loads on mount', async () => {
    wrap(<LiveStreamsTab />);

    expect(socketMock.emit).toHaveBeenCalledWith('streams:subscribe');
    await waitFor(() => expect(mockList).toHaveBeenCalled());
  });

  it('resubscribes after a reconnect, since the server forgets the room', () => {
    const { unmount } = wrap(<LiveStreamsTab />);
    const onConnect = socketMock.on.mock.calls.find(([event]) => event === 'connect')?.[1];
    socketMock.emit.mockClear();

    onConnect();
    expect(socketMock.emit).toHaveBeenCalledWith('streams:subscribe');

    unmount();
    expect(socketMock.off).toHaveBeenCalledWith('connect', onConnect);
  });

  it('unsubscribes on unmount so the server stops polling dataprep', () => {
    const { unmount } = wrap(<LiveStreamsTab />);

    unmount();

    expect(socketMock.emit).toHaveBeenCalledWith('streams:unsubscribe');
  });

  it('does not poll while the socket is connected', async () => {
    vi.useFakeTimers();
    wrap(<LiveStreamsTab />);

    const initialCalls = mockList.mock.calls.length;
    vi.advanceTimersByTime(20000);

    // The socket broadcast is the freshness source; the interval is only a
    // fallback.
    expect(mockList.mock.calls.length).toBe(initialCalls);
  });

  it('falls back to polling when the socket is down', () => {
    vi.useFakeTimers();
    socketMock.connected = false;
    wrap(<LiveStreamsTab />);

    const initialCalls = mockList.mock.calls.length;
    vi.advanceTimersByTime(11000);

    expect(mockList.mock.calls.length).toBeGreaterThan(initialCalls);
  });

  it('starts polling when the socket drops while the tab is open', () => {
    vi.useFakeTimers();
    wrap(<LiveStreamsTab />);

    vi.advanceTimersByTime(10000);
    const beforeDrop = mockList.mock.calls.length;

    // The interval checks `socket.connected` per tick rather than being
    // installed conditionally, so a mid-session drop is covered.
    socketMock.connected = false;
    vi.advanceTimersByTime(6000);

    expect(mockList.mock.calls.length).toBeGreaterThan(beforeDrop);
  });

  it('shows the empty state when no streams are registered', async () => {
    wrap(<LiveStreamsTab />);

    await waitFor(() => expect(screen.getByText('noStreamsAvailable')).toBeTruthy());
  });

  it('renders registered streams', async () => {
    mockList.mockResolvedValue({ count: 1, streams: [makeStream()] });
    const store = makeStore();
    store.dispatch(StreamsActions.streamsSync([makeStream()]));

    wrap(<LiveStreamsTab />, store);

    await waitFor(() => expect(screen.getByText('lobby-cam')).toBeTruthy());
  });

  it('distinguishes an empty filter result from an empty registry', async () => {
    mockList.mockResolvedValue({ count: 1, streams: [makeStream()] });
    const store = makeStore();

    const { container } = wrap(<LiveStreamsTab />, store);
    await waitFor(() => expect(screen.getByText('lobby-cam')).toBeTruthy());

    const search = container.querySelector('#stream-tag-filter') as HTMLInputElement;
    const { fireEvent } = await import('@testing-library/react');
    fireEvent.change(search, { target: { value: 'nothing-matches' } });

    await waitFor(() => expect(screen.getByText('noStreamsMatchFilter')).toBeTruthy());
    expect(screen.queryByText('noStreamsAvailable')).toBeNull();
  });

  it('filters by state locally and keeps the registry for an empty match', async () => {
    mockList.mockResolvedValue({ count: 1, streams: [makeStream()] });
    const store = makeStore();

    wrap(<LiveStreamsTab />, store);
    await waitFor(() => expect(screen.getByText('lobby-cam')).toBeTruthy());
    const { act } = await import('@testing-library/react');
    act(() => {
      store.dispatch(StreamsActions.setFilters({ state: LiveStreamState.PAUSED }));
    });

    await waitFor(() => expect(screen.getByText('noStreamsMatchFilter')).toBeTruthy());
    expect(screen.queryByText('noStreamsAvailable')).toBeNull();
    expect(store.getState().streams.streams).toHaveLength(1);
    expect(mockList).toHaveBeenCalledWith({});
  });

  // StreamFormModal seeds its state once per mount, so LiveStreamsTab must
  // pass a `key` that changes with the edited stream. Without it, editing a
  // second camera would silently show the first camera's values.
  it('repopulates the edit form when a different stream is edited', async () => {
    const second = makeStream({
      stream_id: 'stream-2',
      stream_name: 'dock-cam',
      stream_url: 'rtsp://cam-2:554/live',
    });
    mockList.mockResolvedValue({ count: 2, streams: [makeStream(), second] });

    const { fireEvent } = await import('@testing-library/react');
    wrap(<LiveStreamsTab />);
    await waitFor(() => expect(screen.getByText('lobby-cam')).toBeTruthy());

    const openEdit = (streamId: string) => {
      fireEvent.click(screen.getByTestId(`stream-edit-${streamId}`));
    };

    openEdit('stream-1');
    await waitFor(() => expect(screen.getByTestId('stream-url-readonly').textContent).toBe('rtsp://cam-1:554/live'));

    const formModal = screen.getByTestId('stream-url-readonly').closest('.cds--modal') as HTMLElement;
    fireEvent.click(
      Array.from(formModal.querySelectorAll('button')).find((button) => button.textContent === 'cancel') as Element,
    );
    openEdit('stream-2');

    await waitFor(() => expect(screen.getByTestId('stream-url-readonly').textContent).toBe('rtsp://cam-2:554/live'));
  });

  // Row actions stay inline buttons so they work inside dialogs as well as on
  // the page (Carbon's OverflowMenu portals at z-index 6000, below modals).
  it('exposes row actions as inline buttons, not a portalled overflow menu', async () => {
    mockList.mockResolvedValue({ count: 1, streams: [makeStream()] });

    const { fireEvent } = await import('@testing-library/react');
    wrap(<LiveStreamsTab />);
    await waitFor(() => expect(screen.getByText('lobby-cam')).toBeTruthy());

    expect(document.querySelector('.cds--overflow-menu')).toBeNull();

    const row = screen.getByTestId('stream-row-stream-1');
    for (const action of ['toggle', 'edit', 'delete']) {
      const button = screen.getByTestId(`stream-${action}-stream-1`);
      expect(row.contains(button)).toBe(true);
    }

    // The delete action reaches its confirmation dialog.
    fireEvent.click(screen.getByTestId('stream-delete-stream-1'));
    await waitFor(() => expect(screen.getByText('confirmDeleteStreamBody')).toBeTruthy());
  });

  it('surfaces a load error inline rather than silently showing an empty list', async () => {
    mockList.mockRejectedValue(new Error('dataprep down'));

    wrap(<LiveStreamsTab />);

    await waitFor(() => expect(screen.getByText('Unable to load live streams.')).toBeTruthy());
  });
});
