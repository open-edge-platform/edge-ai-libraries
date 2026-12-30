// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { act, renderHook } from '@testing-library/react';
import { combineReducers, configureStore } from '@reduxjs/toolkit';
import { ReactNode } from 'react';
import { Provider } from 'react-redux';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useHashRoute } from '../hooks/useHashRoute';
import { SearchReducers } from '../redux/search/searchSlice';
import { SummaryReducers } from '../redux/summary/summarySlice';
import { VideoChunkReducer } from '../redux/summary/videoChunkSlice';
import { VideoFrameReducer } from '../redux/summary/videoFrameSlice';
import { AppView, MuxFeatures, VideosTab } from '../redux/ui/ui.model';
import { UIActions, UIReducer } from '../redux/ui/ui.slice';

vi.mock('../config', () => ({
  APP_URL: 'http://localhost',
  FEATURE_SUMMARY: 'FEATURE_ON',
  FEATURE_SEARCH: 'FEATURE_ON',
  FEATURE_MUX: 'SEARCH_SUMMARY',
  FEATURE_LIVE_STREAMS: 'FEATURE_ON',
}));

const summary = (stateId: string) => ({ stateId, chunks: [], frames: [], frameSummaries: [] });

const setup = (hash: string) => {
  window.history.replaceState(null, '', `/summary/${hash}`);
  const store = configureStore({
    reducer: combineReducers({
      summaries: SummaryReducers,
      search: SearchReducers,
      ui: UIReducer,
      videoChunks: VideoChunkReducer,
      videoFrames: VideoFrameReducer,
    }),
    middleware: (getDefault) => getDefault({ serializableCheck: false, immutableCheck: false }),
  });
  // The sidebar starts the summary reload before the hook mounts.
  store.dispatch({ type: 'summary/load/pending' });
  const wrapper = ({ children }: { children: ReactNode }) => <Provider store={store}>{children}</Provider>;
  renderHook(() => useHashRoute(), { wrapper });
  return store;
};

const loadSummaries = (store: ReturnType<typeof setup>, ids: string[]) =>
  act(() => {
    store.dispatch({ type: 'summary/load/fulfilled', payload: ids.map(summary) });
  });

describe('useHashRoute', () => {
  beforeEach(() => localStorage.clear());

  it('opens the page named in the hash', () => {
    const store = setup('#/videos/streams');

    expect(store.getState().ui.view).toBe(AppView.VIDEOS);
    expect(store.getState().ui.videosTab).toBe(VideosTab.STREAMS);
    expect(window.location.hash).toBe('#/videos/streams');
  });

  it('selects a deep-linked summary once the list has loaded, keeping the prefix path', () => {
    const store = setup('#/summaries/b');
    expect(window.location.hash).toBe('#/summaries/b');

    loadSummaries(store, ['a', 'b']);

    expect(store.getState().summaries.selectedSummary).toBe('b');
    expect(window.location.pathname).toBe('/summary/');
    expect(window.location.hash).toBe('#/summaries/b');
  });

  it('falls back to the default summary when the linked one no longer exists', () => {
    const store = setup('#/summaries/gone');

    loadSummaries(store, ['a']);

    expect(store.getState().summaries.selectedSummary).toBe('a');
    expect(window.location.hash).toBe('#/summaries/a');
  });

  it('corrects a link to a missing item followed while the app is open', () => {
    const store = setup('#/summaries');
    loadSummaries(store, ['a']);
    const push = vi.spyOn(window.history, 'pushState');

    act(() => {
      window.history.pushState(null, '', '/summary/#/summaries/gone');
      window.dispatchEvent(new HashChangeEvent('hashchange'));
    });

    expect(store.getState().summaries.selectedSummary).toBe('a');
    expect(window.location.hash).toBe('#/summaries/a');
    expect(push).toHaveBeenCalledTimes(1);
    push.mockRestore();
  });

  it('pushes history on navigation and applies Back', () => {
    const store = setup('#/summaries');
    loadSummaries(store, ['a']);
    const push = vi.spyOn(window.history, 'pushState');

    act(() => {
      store.dispatch(UIActions.openVideos());
    });
    expect(push).toHaveBeenCalledTimes(1);
    expect(window.location.hash).toBe('#/videos');

    act(() => {
      window.history.replaceState(null, '', '/summary/#/summaries/a');
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    expect(store.getState().ui.view).toBe(AppView.MAIN);
    expect(store.getState().ui.selectedMux).toBe(MuxFeatures.SUMMARY);
    expect(store.getState().summaries.selectedSummary).toBe('a');
    expect(push).toHaveBeenCalledTimes(1);
    push.mockRestore();
  });

  it('records the search page and writes nothing for an unknown hash', () => {
    const store = setup('#/nowhere');
    loadSummaries(store, ['a']);
    expect(window.location.hash).toBe('#/summaries/a');

    act(() => {
      store.dispatch(UIActions.setMux(MuxFeatures.SEARCH));
    });

    expect(window.location.hash).toBe('#/search');
  });

  it('replaces an unknown hash typed while the app is open with the current page', () => {
    const store = setup('#/summaries');
    loadSummaries(store, ['a']);
    const before = window.history.length;

    act(() => {
      window.history.replaceState(null, '', '/summary/#/nonsense');
      window.dispatchEvent(new HashChangeEvent('hashchange'));
    });

    expect(window.location.hash).toBe('#/summaries/a');
    expect(window.history.length).toBe(before);
  });
});
