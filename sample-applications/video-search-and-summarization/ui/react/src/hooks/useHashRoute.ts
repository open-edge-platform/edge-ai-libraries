// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { useEffect, useRef } from 'react';
import { useStore } from 'react-redux';
import { FEATURE_LIVE_STREAMS, FEATURE_SEARCH, FEATURE_SUMMARY } from '../config';
import { openQuery, openSummary } from '../redux/navigation';
import type { RootState } from '../redux/store';
import { useAppDispatch, useAppSelector } from '../redux/store';
import { StateStatus } from '../redux/summary/summary';
import { AppView, MuxFeatures, VideosTab } from '../redux/ui/ui.model';
import { UIActions } from '../redux/ui/ui.slice';
import { FEATURE_STATE } from '../utils/constant';
import { availableSettingsTabs } from '../components/Settings/settingsTabs';
import { AppRoute, RouteFeatures, formatRoute, parseHash, sanitizeRoute, shouldReplace } from '../utils/hashRoute';

const features: RouteFeatures = {
  summary: FEATURE_SUMMARY === FEATURE_STATE.ON,
  search: FEATURE_SEARCH === FEATURE_STATE.ON,
  streams: FEATURE_SEARCH === FEATURE_STATE.ON && FEATURE_LIVE_STREAMS === FEATURE_STATE.ON,
};

const readRoute = () => sanitizeRoute(parseHash(window.location.hash), features);

export const routeFromState = (state: RootState): AppRoute => {
  if (state.ui.view === AppView.SETTINGS) {
    return state.ui.settingsTab ? { page: 'settings', id: state.ui.settingsTab } : { page: 'settings' };
  }
  if (state.ui.view === AppView.VIDEOS) {
    return { page: features.streams && state.ui.videosTab === VideosTab.STREAMS ? 'streams' : 'videos' };
  }
  if (state.ui.selectedMux === MuxFeatures.SEARCH) {
    return state.search.selectedQuery ? { page: 'search', id: state.search.selectedQuery } : { page: 'search' };
  }
  return state.summaries.selectedSummary
    ? { page: 'summaries', id: state.summaries.selectedSummary }
    : { page: 'summaries' };
};

/**
 * Keeps the URL hash and the visible page in sync: navigation pushes history
 * entries (so browser Back works), and a hash typed, bookmarked, or reached via
 * Back/Forward is applied to the store. An id in the hash is held until its list
 * has loaded from the server, then selected (or dropped if it no longer exists).
 */
export const useHashRoute = () => {
  const dispatch = useAppDispatch();
  const store = useStore<RootState>();
  const pending = useRef<AppRoute | null>(null);
  const summaryLoadSeen = useRef(false);

  const ui = useAppSelector((state) => state.ui);
  const selectedSummary = useAppSelector((state) => state.summaries.selectedSummary);
  const summaryStatus = useAppSelector((state) => state.summaries.status);
  const summaryCount = useAppSelector((state) => Object.keys(state.summaries.summaries).length);
  const selectedQuery = useAppSelector((state) => state.search.selectedQuery);
  const searchTriggerLoad = useAppSelector((state) => state.search.triggerLoad);
  const queryCount = useAppSelector((state) => state.search.searchQueries.length);

  // Summaries are persisted locally and reloaded on startup; ids only count once that reload ran.
  const noteSummaryLoad = () => {
    if (store.getState().summaries.status === StateStatus.LOADING) summaryLoadSeen.current = true;
  };

  const writeUrl = (replace = false) => {
    const next = routeFromState(store.getState());
    const waiting = pending.current;
    if (waiting) {
      if (waiting.page === next.page) return;
      pending.current = null;
    }

    const hash = formatRoute(next);
    if (hash === window.location.hash) return;
    const url = `${window.location.pathname}${window.location.search}${hash}`;
    if (replace || shouldReplace(readRoute(), next)) {
      window.history.replaceState(window.history.state, '', url);
    } else {
      window.history.pushState(null, '', url);
    }
  };

  // Selects a deep-linked id once its list is authoritative (loaded from the server).
  const resolvePending = () => {
    noteSummaryLoad();
    const route = pending.current;
    if (!route?.id) return;
    const state = store.getState();

    if (route.page === 'summaries') {
      if (!summaryLoadSeen.current || state.summaries.status === StateStatus.LOADING) return;
      pending.current = null;
      if (state.summaries.summaries[route.id]) dispatch(openSummary(route.id));
      // A stale link is corrected in place so Back does not return to it.
      else writeUrl(true);
    } else if (route.page === 'search') {
      if (state.search.triggerLoad) return;
      pending.current = null;
      if (state.search.searchQueries.some((query) => query.queryId === route.id)) dispatch(openQuery(route.id));
      else writeUrl(true);
    }
  };

  const applyRoute = (route: AppRoute | null) => {
    pending.current = null;
    if (!route) {
      // An unrecognised hash is replaced with the current page's route.
      writeUrl(true);
      return;
    }
    switch (route.page) {
      case 'summaries':
        dispatch(UIActions.setMux(MuxFeatures.SUMMARY));
        break;
      case 'search':
        dispatch(UIActions.setMux(MuxFeatures.SEARCH));
        break;
      case 'videos':
        dispatch(UIActions.openVideos(VideosTab.VIDEOS));
        break;
      case 'streams':
        dispatch(UIActions.openVideos(VideosTab.STREAMS));
        break;
      case 'settings': {
        const tab = availableSettingsTabs(features).find((id) => id === route.id) ?? null;
        dispatch(UIActions.openSettings(tab));
        // An unknown or unavailable tab is dropped from the URL.
        if (route.id && !tab) writeUrl(true);
        return;
      }
    }
    if (route.id) {
      pending.current = route;
      resolvePending();
    }
  };

  useEffect(() => {
    noteSummaryLoad();
    applyRoute(readRoute());
    const onLocationChange = () => applyRoute(readRoute());
    // Back/Forward fire popstate; a hand-edited hash fires hashchange too. Applying is idempotent.
    window.addEventListener('popstate', onLocationChange);
    window.addEventListener('hashchange', onLocationChange);
    return () => {
      window.removeEventListener('popstate', onLocationChange);
      window.removeEventListener('hashchange', onLocationChange);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    resolvePending();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [summaryStatus, summaryCount, searchTriggerLoad, queryCount]);

  // Reads the store directly: it already reflects a route applied earlier in this commit.
  useEffect(() => {
    writeUrl();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ui.view, ui.videosTab, ui.settingsTab, ui.selectedMux, selectedSummary, selectedQuery]);
};

export default useHashRoute;
