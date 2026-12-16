// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { configureStore } from '@reduxjs/toolkit';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { Provider } from 'react-redux';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AppSidebar from '../components/AppSidebar/AppSidebar';
import Navbar from '../components/Navbar/Navbar';
import notificationReducer from '../redux/notification/notificationSlice';
import { SearchActions, SearchLoad, SearchReducers } from '../redux/search/searchSlice';
import type { SearchQuery } from '../redux/search/search';
import { StreamsReducers } from '../redux/streams/streamsSlice';
import { SummaryReducers } from '../redux/summary/summarySlice';
import { VideoChunkReducer } from '../redux/summary/videoChunkSlice';
import { VideoFrameReducer } from '../redux/summary/videoFrameSlice';
import { AppView, MuxFeatures } from '../redux/ui/ui.model';
import { SIDEBAR_COLLAPSED_KEY, SIDEBAR_WIDTH_KEY, UIReducer } from '../redux/ui/ui.slice';
import { VideoReducers } from '../redux/video/videoSlice';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

// The recents lists load from the server; their own tests cover them.
vi.mock('../components/Summaries/SummarySideBar', () => ({
  default: ({ active }: { active: boolean }) => <div data-testid='recent-summaries' data-active={active} />,
}));
vi.mock('../components/Search/SearchSidebar', () => ({
  default: ({ active }: { active: boolean }) => <div data-testid='recent-searches' data-active={active} />,
}));

// The create wizards fetch their config on mount; their own tests cover them.
vi.mock('../components/VideoActions/SummarizeModal', () => ({ default: () => null }));
vi.mock('../components/VideoActions/VideoEmbeddingModal', () => ({ default: () => null }));

vi.mock('../socket', () => ({
  socket: { emit: vi.fn(), on: vi.fn(), off: vi.fn(), connected: true },
}));

vi.mock('../redux/streams/streamsApi', () => ({
  streamsApi: {
    list: vi.fn(async () => ({ count: 0, streams: [] })),
    createStream: vi.fn(),
    updateStream: vi.fn(),
    deleteStream: vi.fn(),
    setState: vi.fn(),
  },
  streamErrorMessage: (_error: unknown, fallback: string) => fallback,
}));

// Hoisted so the `vi.mock` factory below - which vitest lifts above the
// imports - can close over it.
const flags = vi.hoisted(() => ({
  FEATURE_SEARCH: 'FEATURE_ON',
  FEATURE_SUMMARY: 'FEATURE_ON',
  FEATURE_CAMERA_CONFIG: 'FEATURE_OFF',
  FEATURE_LIVE_STREAMS: 'FEATURE_OFF',
}));

vi.mock('../config.ts', () => ({
  APP_URL: 'http://localhost:3000',
  ASSETS_ENDPOINT: '',
  SOCKET_APPEND: 'CONFIG_OFF',
  FEATURE_MUX: 'ATOMIC',
  NVR_API_BASE: 'http://nvr',
  APP_SUBTITLE: 'Acme Labs',
  APP_VERSION: '2026.2.0',
  DOCS_BASE_URL: 'https://docs.example/dev',
  get FEATURE_SEARCH() {
    return flags.FEATURE_SEARCH;
  },
  get FEATURE_SUMMARY() {
    return flags.FEATURE_SUMMARY;
  },
  get FEATURE_CAMERA_CONFIG() {
    return flags.FEATURE_CAMERA_CONFIG;
  },
  get FEATURE_LIVE_STREAMS() {
    return flags.FEATURE_LIVE_STREAMS;
  },
}));

const makeStore = () =>
  configureStore({
    reducer: {
      videoChunks: VideoChunkReducer,
      videoFrames: VideoFrameReducer,
      videos: VideoReducers,
      notifications: notificationReducer,
      summaries: SummaryReducers,
      search: SearchReducers,
      streams: StreamsReducers,
      ui: UIReducer,
    },
  });

const renderShell = () => {
  const store = makeStore();
  render(
    <Provider store={store}>
      <AppSidebar />
      <Navbar />
    </Provider>,
  );
  return store;
};

const setFlags = (search: string, summary: string, cameras = 'FEATURE_OFF', streams = 'FEATURE_OFF') => {
  flags.FEATURE_SEARCH = search;
  flags.FEATURE_SUMMARY = summary;
  flags.FEATURE_CAMERA_CONFIG = cameras;
  flags.FEATURE_LIVE_STREAMS = streams;
};

const navIds = () =>
  screen
    .getAllByRole('button')
    .filter((b) => b.dataset.testid?.startsWith('nav-'))
    .map((b) => b.dataset.testid);

describe('App shell navigation', () => {
  beforeEach(() => localStorage.clear());

  it.each([
    ['summary', 'FEATURE_OFF', 'FEATURE_ON', ['nav-summaries', 'nav-videos', 'nav-settings'], ['recent-summaries']],
    ['search', 'FEATURE_ON', 'FEATURE_OFF', ['nav-search', 'nav-videos', 'nav-settings'], ['recent-searches']],
    [
      'dual',
      'FEATURE_ON',
      'FEATURE_ON',
      ['nav-summaries', 'nav-search', 'nav-videos', 'nav-settings'],
      ['recent-summaries', 'recent-searches'],
    ],
  ])('offers only the pages and recents of %s mode', (_mode, search, summary, pages, recents) => {
    setFlags(search, summary);
    renderShell();

    expect(navIds()).toEqual(pages);
    for (const id of recents) expect(screen.getByTestId(id)).toBeTruthy();
    expect(screen.queryAllByTestId(/recent-/)).toHaveLength(recents.length);
  });

  it('has no Videos button or back link in the top bar', () => {
    setFlags('FEATURE_ON', 'FEATURE_ON', 'FEATURE_ON', 'FEATURE_ON');
    renderShell();

    expect(screen.queryByTestId('videos-button')).toBeNull();
    expect(screen.queryByTestId('live-streams-button')).toBeNull();
    expect(screen.queryByText('ConfigureCameras')).toBeNull();
  });

  it('switches pages, marks the current one and titles the top bar', () => {
    setFlags('FEATURE_ON', 'FEATURE_ON');
    const store = renderShell();
    const title = () => screen.getByRole('heading', { level: 1 }).textContent;

    expect(screen.getByTestId('nav-summaries').getAttribute('aria-current')).toBe('page');
    expect(title()).toBe('navSummaries');
    expect(screen.getByTestId('recent-summaries').dataset.active).toBe('true');

    fireEvent.click(screen.getByTestId('nav-videos'));
    expect(store.getState().ui.view).toBe(AppView.VIDEOS);
    expect(screen.getByTestId('nav-videos').getAttribute('aria-current')).toBe('page');
    expect(screen.getByTestId('nav-summaries').getAttribute('aria-current')).toBeNull();
    expect(screen.getByTestId('recent-summaries').dataset.active).toBe('false');
    expect(title()).toBe('libTitle');

    fireEvent.click(screen.getByTestId('nav-search'));
    expect(store.getState().ui.view).toBe(AppView.MAIN);
    expect(store.getState().ui.selectedMux).toBe(MuxFeatures.SEARCH);
    expect(screen.getByTestId('recent-searches').dataset.active).toBe('true');
    expect(title()).toBe('search');
  });

  it('returns to the default page from the brand', () => {
    setFlags('FEATURE_ON', 'FEATURE_ON');
    const store = renderShell();
    fireEvent.click(screen.getByTestId('nav-videos'));

    fireEvent.click(screen.getByTestId('app-brand'));

    expect(store.getState().ui.view).toBe(AppView.MAIN);
    expect(store.getState().ui.selectedMux).toBe(MuxFeatures.SUMMARY);
  });

  it('shows the configured subtitle, the app version and the theme toggle in the sidebar', () => {
    setFlags('FEATURE_ON', 'FEATURE_ON');
    renderShell();
    const sidebar = within(screen.getByTestId('app-sidebar'));
    expect(sidebar.getByText('Acme Labs')).toBeTruthy();
    expect(sidebar.getByTestId('app-version').textContent).toBe('appVersion');
    expect(sidebar.getByTestId('theme-toggle')).toBeTruthy();
    expect(within(screen.getByTestId('app-header')).queryByTestId('theme-toggle')).toBeNull();
  });

  it('collapses to an icon rail, keeps names accessible and remembers the choice', () => {
    setFlags('FEATURE_ON', 'FEATURE_ON');
    renderShell();
    const toggle = screen.getByTestId('sidebar-toggle');
    expect(toggle.getAttribute('aria-expanded')).toBe('true');

    fireEvent.click(toggle);

    expect(screen.getByTestId('app-sidebar').classList).toContain('is-collapsed');
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(screen.getByRole('button', { name: 'libTitle' }).dataset.testid).toBe('nav-videos');
    expect(localStorage.getItem(SIDEBAR_COLLAPSED_KEY)).toBe('true');
    // Collapsing hides the recents but keeps them mounted so they keep loading.
    expect(screen.getByTestId('recent-summaries')).toBeTruthy();
  });

  describe('resizable width', () => {
    const sidebarWidth = () => screen.getByTestId('app-sidebar').style.getPropertyValue('--vss-sb-width');
    const drag = (edge: HTMLElement, fromX: number, toX: number) => {
      fireEvent.pointerDown(edge, { button: 0, pointerId: 1, clientX: fromX });
      fireEvent.pointerMove(edge, { pointerId: 1, clientX: toX });
      fireEvent.pointerUp(edge, { pointerId: 1, clientX: toX });
      fireEvent.click(edge);
    };

    beforeEach(() => {
      setFlags('FEATURE_ON', 'FEATURE_ON');
      localStorage.setItem(SIDEBAR_WIDTH_KEY, '18');
    });

    it('follows a drag of its border, clamps it and remembers it without collapsing', () => {
      renderShell();
      const edge = screen.getByRole('separator', { name: 'sidebarResize' });

      drag(edge, 100, 132);
      expect(sidebarWidth()).toBe('20rem');
      expect(localStorage.getItem(SIDEBAR_WIDTH_KEY)).toBe('20');
      expect(screen.getByTestId('app-sidebar').classList).not.toContain('is-collapsed');

      drag(edge, 100, 1000);
      expect(sidebarWidth()).toBe('28rem');
    });

    it('still collapses on a plain click, and when dragged well past the minimum', () => {
      renderShell();
      fireEvent.click(screen.getByTestId('sidebar-toggle-edge'));
      expect(screen.getByTestId('app-sidebar').classList).toContain('is-collapsed');

      fireEvent.click(screen.getByTestId('sidebar-toggle'));
      drag(screen.getByTestId('sidebar-toggle-edge'), 300, 0);
      expect(screen.getByTestId('app-sidebar').classList).toContain('is-collapsed');
      // Reopening restores the width it had before the collapsing drag.
      expect(localStorage.getItem(SIDEBAR_WIDTH_KEY)).toBe('18');
    });

    it('resizes from the keyboard', () => {
      renderShell();
      const edge = screen.getByRole('separator', { name: 'sidebarResize' });

      fireEvent.keyDown(edge, { key: 'ArrowRight' });
      expect(edge.getAttribute('aria-valuenow')).toBe('19');
      fireEvent.keyDown(edge, { key: 'Home' });
      expect(sidebarWidth()).toBe('14rem');
      fireEvent.keyDown(edge, { key: 'End' });
      expect(sidebarWidth()).toBe('28rem');
      fireEvent.keyDown(edge, { key: 'Enter' });
      expect(screen.getByTestId('app-sidebar').classList).toContain('is-collapsed');
    });
  });

  it('marks Search current only while no past search is open', () => {
    setFlags('FEATURE_ON', 'FEATURE_OFF');
    const store = renderShell();
    const searchNav = () => screen.getByTestId('nav-search').getAttribute('aria-current');
    fireEvent.click(screen.getByTestId('nav-search'));
    expect(searchNav()).toBe('page');

    act(() => {
      store.dispatch(SearchLoad.fulfilled([{ queryId: 'q1', query: 'red' } as SearchQuery], 'load'));
      store.dispatch(SearchActions.selectQuery('q1'));
    });
    expect(searchNav()).toBeNull();

    fireEvent.click(screen.getByTestId('sidebar-toggle'));
    expect(searchNav()).toBe('page');

    fireEvent.click(screen.getByTestId('sidebar-toggle'));
    fireEvent.click(screen.getByTestId('nav-search'));
    expect(searchNav()).toBe('page');
  });

  it('opens a fresh search page from the Search nav item in search-only mode', () => {
    setFlags('FEATURE_ON', 'FEATURE_OFF');
    const store = renderShell();
    fireEvent.click(screen.getByTestId('nav-videos'));

    fireEvent.click(screen.getByTestId('nav-search'));

    expect(store.getState().ui.view).toBe(AppView.MAIN);
    expect(store.getState().search.selectedQuery).toBeNull();
    expect(screen.getByTestId('nav-search').dataset.tour).toBe('search-nav');
  });
});
