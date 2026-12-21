// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { createAsyncThunk, createSelector, createSlice, PayloadAction } from '@reduxjs/toolkit';
import {
  ResultGroupBy,
  ResultSortBy,
  SearchConfig,
  SearchQuery,
  SearchQueryDTO,
  SearchQueryStatus,
  SearchQueryUI,
  SearchRefreshConfig,
  SearchRefreshedPayload,
  SearchResult,
  SearchState,
  TimeFilterSelection,
} from './search';
import { sortResults } from './resultOrder';
import { getSearchResultVideoId } from './searchResult';
import { diffResultKeys, visibleResultKeys } from './resultKey';
import { videoDelete, videoUpdate } from '../video/videoSlice';
import { RootState } from '../store';
import axios from 'axios';
import { APP_URL } from '../../config';

const initialState: SearchState = {
  searchQueries: [],
  unreads: [],
  selectedQuery: null,
  triggerLoad: true,
  suggestedTags: [],
  refreshConfig: null,
  searchConfig: null,
  defaultTopK: undefined,
};

/** Results shown per query until the user picks a count; enough that good matches aren't hidden. */
export const defaultTopk = 10;

// Ensure each query has its own normalized time filter; default to 0 minutes when absent.
const normalizeTimeFilter = (timeFilter?: TimeFilterSelection | null): TimeFilterSelection | null => {
  if (timeFilter === null) return { value: 0, unit: 'minutes' };
  if (!timeFilter || typeof timeFilter !== 'object') return { value: 0, unit: 'minutes' };
  return {
    ...timeFilter,
    value: timeFilter.value ?? 0,
    unit: timeFilter.unit ?? 'minutes',
  };
};

/** Socket updates may carry only the fields that changed. */
type SearchQueryUpdate = Partial<SearchQuery> & { queryId: string };

/** Records a delivered refresh: when, and which visible clips it added or removed. */
const markRefreshed = (query: SearchQueryUI, previousKeys: string[], at: number) => {
  const { added, removed } = diffResultKeys(previousKeys, visibleResultKeys(query.results, query.topK));
  query.refreshedAt = at;
  query.refreshDelta = { added: added.length, removed };
  query.newResultKeys = added;
};

/** "New" badges describe the last refresh only while the user stays on that query. */
const clearNewBadges = (state: SearchState, queryId: string | null) => {
  const query = queryId ? state.searchQueries.find((item) => item.queryId === queryId) : undefined;
  if (query) delete query.newResultKeys;
};

export const SearchSlice = createSlice({
  name: 'search',
  initialState,
  reducers: {
    selectQuery: (state: SearchState, action: PayloadAction<string | null>) => {
      if (action.payload) {
        if (action.payload !== state.selectedQuery) {
          const index = state.searchQueries.findIndex((query) => query.queryId === action.payload);
          if (index !== -1) {
            clearNewBadges(state, state.selectedQuery);
            state.selectedQuery = action.payload;
          }
        }

        state.unreads = state.unreads.filter((id) => id !== action.payload);
        state.selectionCleared = false;
      }
    },
    /** Back to the empty search page; background updates then leave the selection alone. */
    clearSelection: (state: SearchState) => {
      clearNewBadges(state, state.selectedQuery);
      state.selectedQuery = null;
      state.selectionCleared = true;
    },
    searchRefreshed: (state: SearchState, action: PayloadAction<SearchRefreshedPayload>) => {
      const query = state.searchQueries.find((item) => item.queryId === action.payload.queryId);
      if (query) query.lastRefreshedAt = action.payload.lastRefreshedAt;
    },
    removeSearchQuery: (state: SearchState, action) => {
      state.searchQueries = state.searchQueries.filter((query) => query.queryId !== action.payload.queryId);
    },
    updateSearchQuery: {
      // Stamped here because reducers must stay pure.
      prepare: (query: SearchQueryUpdate) => ({ payload: query, meta: { receivedAt: Date.now() } }),
      reducer: (state: SearchState, action: PayloadAction<SearchQueryUpdate, string, { receivedAt: number }>) => {
        const index = state.searchQueries.findIndex((query) => query.queryId === action.payload.queryId);
        const currentTopK = index !== -1 ? state.searchQueries[index].topK : (state.defaultTopK ?? defaultTopk);
        const currentGroupBy = index !== -1 ? state.searchQueries[index].groupBy : undefined;
        const currentSortBy = index !== -1 ? state.searchQueries[index].sortBy : undefined;
        // Snapshot before the list is rebuilt below, so change detection compares
        // against the previous results rather than the freshly written ones.
        const previousResults = index !== -1 ? JSON.stringify(state.searchQueries[index].results ?? []) : null;
        const previousKeys =
          index !== -1
            ? (state.searchQueries[index].refreshBaseKeys ??
              visibleResultKeys(state.searchQueries[index].results, currentTopK))
            : [];
        const merged =
          index !== -1
            ? {
                ...state.searchQueries[index],
                ...action.payload,
                topK: currentTopK,
                groupBy: currentGroupBy,
                sortBy: currentSortBy,
              }
            : { ...action.payload, topK: currentTopK, groupBy: currentGroupBy, sortBy: currentSortBy };

        // Normalize per-query time filter to avoid leaking values across queries.
        merged.timeFilter = normalizeTimeFilter(merged.timeFilter);

        const hasResults = Array.isArray(merged.results) && merged.results.length > 0;
        const normalized = {
          ...merged,
          queryStatus:
            hasResults && merged.queryStatus === SearchQueryStatus.RUNNING
              ? SearchQueryStatus.IDLE
              : merged.queryStatus,
        } as SearchQueryUI;

        if (index !== -1) {
          // Update in place. Watched queries are re-run by the directory watcher on
          // every new video, and moving the entry would reshuffle the sidebar each time.
          state.searchQueries[index] = normalized;
          // Deduplicate any stale copies that a previous append-based update left behind.
          state.searchQueries = state.searchQueries.filter(
            (query, at) => at === index || query.queryId !== action.payload.queryId,
          );
        } else {
          state.searchQueries.push(normalized);
        }

        // The backend only pushes an update when results actually changed, but the
        // UI guards too: never mark the query the user is currently viewing as
        // unread, and never steal the selection away from another query.
        const isSelected = state.selectedQuery === action.payload.queryId;
        const resultsChanged = previousResults === null || previousResults !== JSON.stringify(normalized.results ?? []);

        if (!isSelected && resultsChanged && !state.unreads.includes(action.payload.queryId)) {
          state.unreads.push(action.payload.queryId);
        }

        // A watch refresh, or a re-run whose results arrive by socket first. The
        // first results of a new query are not a refresh.
        const updated = state.searchQueries.find((query) => query.queryId === action.payload.queryId);
        if (updated && index !== -1 && resultsChanged && (previousKeys.length > 0 || updated.refreshBaseKeys)) {
          markRefreshed(updated, previousKeys, action.meta.receivedAt);
        }

        // Only auto-select when nothing is selected yet, so a background refresh
        // cannot pull the user away from the query they are reading.
        if (!state.selectedQuery && !state.selectionCleared) {
          state.selectedQuery = action.payload.queryId;
        }
      },
    },
    syncSearch: (state: SearchState, action) => {
      const index = state.searchQueries.findIndex((query) => query.queryId === action.payload.queryId);
      if (index !== -1) {
        state.searchQueries[index] = { ...state.searchQueries[index], ...action.payload };
        state.unreads.push(action.payload.queryId);
      }
    },
    markRead: (state: SearchState, action) => {
      const queryId = action.payload.queryId;
      state.unreads = state.unreads.filter((id) => id !== queryId);
    },
    setDefaultTopK: (state: SearchState, action: PayloadAction<number>) => {
      state.defaultTopK = action.payload;
    },
    updateTopK: (state: SearchState, action: PayloadAction<{ queryId: string; topK: number }>) => {
      state.searchQueries[state.searchQueries.findIndex((query) => query.queryId === action.payload.queryId)].topK =
        action.payload.topK;
    },
    setGroupBy: (state: SearchState, action: PayloadAction<{ queryId: string; groupBy: ResultGroupBy }>) => {
      const index = state.searchQueries.findIndex((query) => query.queryId === action.payload.queryId);
      if (index !== -1) {
        state.searchQueries[index].groupBy = action.payload.groupBy;
      }
    },
    setSortBy: (state: SearchState, action: PayloadAction<{ queryId: string; sortBy: ResultSortBy }>) => {
      const index = state.searchQueries.findIndex((query) => query.queryId === action.payload.queryId);
      if (index !== -1) {
        state.searchQueries[index].sortBy = action.payload.sortBy;
      }
    },
    updateTimeFilter: (
      state: SearchState,
      action: PayloadAction<{ queryId: string; timeFilter: TimeFilterSelection | null }>,
    ) => {
      const index = state.searchQueries.findIndex((query) => query.queryId === action.payload.queryId);
      if (index !== -1) {
        state.searchQueries[index].timeFilter = normalizeTimeFilter(action.payload.timeFilter);
        state.searchQueries[index].queryStatus = SearchQueryStatus.RUNNING; // mark in-progress so UI greys out
      }
    },
    updateMinPeakScore: (state: SearchState, action: PayloadAction<{ queryId: string; minPeakScore: number }>) => {
      const index = state.searchQueries.findIndex((query) => query.queryId === action.payload.queryId);
      if (index !== -1) {
        state.searchQueries[index].minPeakScore = action.payload.minPeakScore;
        state.searchQueries[index].queryStatus = SearchQueryStatus.RUNNING;
      }
    },
    updateTags: (state: SearchState, action: PayloadAction<{ queryId: string; tags: string[] }>) => {
      const index = state.searchQueries.findIndex((query) => query.queryId === action.payload.queryId);
      if (index !== -1) {
        state.searchQueries[index].tags = action.payload.tags;
        state.searchQueries[index].queryStatus = SearchQueryStatus.RUNNING;
      }
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(SearchLoad.pending, (state) => {
        state.listLoading = true;
      })
      .addCase(SearchLoad.fulfilled, (state, action) => {
        state.triggerLoad = false;
        state.listLoading = false;
        if (action.payload.length === 0) {
          state.searchQueries = [];
        } else {
          // Reloading the list keeps each query's view choices (count, grouping, order).
          const previous = new Map(state.searchQueries.map((query) => [query.queryId, query]));
          state.searchQueries = action.payload.map((query) => {
            const known = previous.get(query.queryId);
            return {
              ...query,
              topK: known?.topK ?? state.defaultTopK ?? defaultTopk,
              groupBy: known?.groupBy ?? 'none',
              sortBy: known?.sortBy ?? 'relevance',
              timeFilter: normalizeTimeFilter(query.timeFilter),
            };
          });
        }
      })
      .addCase(SearchSync.fulfilled, (state, action) => {
        if (action.payload && action.payload.queryId) {
          const index = state.searchQueries.findIndex((query) => query.queryId === action.payload!.queryId);
          if (index !== -1) {
            state.searchQueries[index] = {
              ...state.searchQueries[index],
              ...action.payload,
              timeFilter: normalizeTimeFilter(action.payload.timeFilter),
            };
          }
        }
      })
      .addCase(LoadTags.fulfilled, (state, action) => {
        state.suggestedTags = Array.isArray(action.payload) ? action.payload : [];
      })
      .addCase(LoadRefreshConfig.fulfilled, (state, action) => {
        state.refreshConfig = action.payload;
      })
      .addCase(LoadSearchConfig.fulfilled, (state, action) => {
        state.searchConfig = action.payload;
      })
      .addCase(SearchLoad.rejected, (state) => {
        state.triggerLoad = false;
        state.listLoading = false;
        state.searchQueries = [];
      })
      .addCase(RerunSearch.fulfilled, (state, action) => {
        const index = state.searchQueries.findIndex((query) => query.queryId === action.payload.queryId);
        if (index !== -1) {
          const previous = state.searchQueries[index];
          const previousKeys = previous.refreshBaseKeys ?? visibleResultKeys(previous.results, previous.topK);
          const { refreshedAt, ...fresh } = action.payload;
          const next: SearchQueryUI = {
            ...previous,
            ...fresh,
            timeFilter: normalizeTimeFilter(fresh.timeFilter),
          };
          delete next.refreshBaseKeys;
          // Stamped even when nothing changed, so the user sees the re-run happened.
          markRefreshed(next, previousKeys, refreshedAt);
          state.searchQueries[index] = next;
        }
      })
      .addCase(RerunSearch.rejected, (state, action) => {
        const { queryId } = action.meta.arg;
        const index = state.searchQueries.findIndex((query) => query.queryId === queryId);
        if (index !== -1) {
          state.searchQueries[index].queryStatus = SearchQueryStatus.ERROR;
          delete state.searchQueries[index].refreshBaseKeys;
        }
      })
      .addCase(RerunSearch.pending, (state, action) => {
        const { queryId } = action.meta.arg;
        const index = state.searchQueries.findIndex((query) => query.queryId === queryId);
        if (index !== -1) {
          const query = state.searchQueries[index];
          query.queryStatus = SearchQueryStatus.RUNNING;
          query.refreshBaseKeys = visibleResultKeys(query.results, query.topK);
        }
      })
      .addCase(SearchAdd.fulfilled, (state, action) => {
        const existingIndex = state.searchQueries.findIndex((query) => query.queryId === action.payload.queryId);
        // A count picked before searching wins over one a socket update filled in first.
        const existingTopK =
          action.meta.arg.topK ??
          (existingIndex !== -1 ? state.searchQueries[existingIndex].topK : (state.defaultTopK ?? defaultTopk));
        const existing = existingIndex !== -1 ? state.searchQueries[existingIndex] : undefined;

        const merged = {
          ...(existingIndex !== -1 ? state.searchQueries[existingIndex] : {}),
          ...action.payload,
          topK: existingTopK,
          groupBy: existing?.groupBy ?? 'none',
          sortBy: existing?.sortBy ?? 'relevance',
          timeFilter: normalizeTimeFilter(action.payload.timeFilter),
        };

        state.searchQueries = [
          ...state.searchQueries.filter((query) => query.queryId !== action.payload.queryId),
          merged,
        ];

        state.selectedQuery = action.payload.queryId;
        state.selectionCleared = false;
      })
      .addCase(SearchWatch.pending, (state, action) => {
        const { queryId, watch } = action.meta.arg;
        const index = state.searchQueries.findIndex((query) => query.queryId === queryId);
        if (index !== -1) {
          state.searchQueries[index].watch = watch;
        }
      })
      // The toggle is applied optimistically; put it back if the server refused it.
      .addCase(SearchWatch.rejected, (state, action) => {
        const { queryId, watch } = action.meta.arg;
        const index = state.searchQueries.findIndex((query) => query.queryId === queryId);
        if (index !== -1) {
          state.searchQueries[index].watch = !watch;
        }
      })
      .addCase(SearchRemove.fulfilled, (state) => {
        state.triggerLoad = true;
      })
      // Results carry a snapshot of the video taken when the query ran; keep the
      // name and tags in step with edits made in the library.
      .addCase(videoUpdate.fulfilled, (state, action) => {
        const { video } = action.payload;
        state.searchQueries.forEach((query) => {
          query.results?.forEach((result) => {
            if (result.streamId || getSearchResultVideoId(result) !== video.videoId) return;
            result.video = { ...result.video, ...video };
            if (result.metadata) {
              const metadata = result.metadata as typeof result.metadata & { video_metadata?: { tags?: unknown } };
              metadata.tags = video.tags.join(',');
              if (metadata.video_metadata) metadata.video_metadata.tags = video.tags;
            }
          });
        });
      })
      // The server drops a deleted video's hits from saved queries; mirror that locally.
      .addCase(videoDelete.fulfilled, (state, action) => {
        const { videoId } = action.payload;
        state.searchQueries.forEach((query) => {
          if (!query.results) return;
          query.results = query.results.filter(
            (result) => result.streamId || getSearchResultVideoId(result) !== videoId,
          );
        });
      });
  },
});

export const LoadTags = createAsyncThunk('search/loadTags', async () => {
  const res = await axios.get<string[]>(`${APP_URL}/tags`);
  return res.data;
});

export const LoadRefreshConfig = createAsyncThunk('search/loadRefreshConfig', async () => {
  const res = await axios.get<SearchRefreshConfig>(`${APP_URL}/search/refresh-config`);
  return res.data;
});

export const LoadSearchConfig = createAsyncThunk('search/loadSearchConfig', async () => {
  const res = await axios.get<SearchConfig>(`${APP_URL}/search/config`);
  return res.data;
});

export const RerunSearch = createAsyncThunk(
  'search/rerun',
  async ({
    queryId,
    timeFilter,
    minPeakScore,
    tags,
  }: {
    queryId: string;
    timeFilter?: TimeFilterSelection | null;
    // Omitted: the server reuses the query's saved value.
    minPeakScore?: number;
    // Omitted: the server reuses the query's saved tags; [] searches every video.
    tags?: string[];
  }) => {
    console.log('[RerunSearch] start', { queryId, timeFilter, minPeakScore, tags });
    const body: { timeFilter?: TimeFilterSelection | null; minPeakScore?: number; tags?: string[] } = {};
    if (timeFilter !== undefined) body.timeFilter = timeFilter;
    if (minPeakScore !== undefined) body.minPeakScore = minPeakScore;
    if (tags !== undefined) body.tags = tags;
    const queryRes = await axios.post<SearchQuery>(
      `${APP_URL}/search/${queryId}/refetch`,
      Object.keys(body).length > 0 ? body : undefined,
    );
    console.log('[RerunSearch] success', { queryId, timeFilter, results: queryRes.data?.results?.length });
    return { ...queryRes.data, refreshedAt: Date.now() };
  },
);

export const SearchRemove = createAsyncThunk('search/remove', async (queryId: string) => {
  const queryRes = await axios.delete<SearchQuery>(`${APP_URL}/search/${queryId}`);
  return queryRes.data;
});

export const SearchSync = createAsyncThunk('search/sync', async (queryId: string) => {
  const res = await axios.post<SearchQuery | null>(`${APP_URL}/search/${queryId}/refetch`);
  return res.data;
});

export const SearchWatch = createAsyncThunk(
  'search/watch',
  async ({ queryId, watch }: { queryId: string; watch: boolean }) => {
    console.log('WATCH DATA', queryId, watch);

    const queryRes = await axios.patch<SearchQuery>(`${APP_URL}/search/${queryId}/watch`, { watch });
    return queryRes.data;
  },
);

export const SearchAdd = createAsyncThunk(
  'search/add',
  async ({
    query,
    image,
    tags,
    timeFilter,
    minPeakScore,
  }: {
    query?: string;
    image?: string;
    tags: string[];
    timeFilter?: TimeFilterSelection | null;
    minPeakScore?: number;
    /** Results to show for the new query; client-side only, the server returns every hit. */
    topK?: number;
  }) => {
    // Image-based search sends `image` and omits the text query; otherwise `query`.
    const searchQuery: SearchQueryDTO = image ? { image } : { query };

    if (tags && tags.length > 0) {
      searchQuery.tags = tags.join(',');
    }

    if (timeFilter !== undefined) {
      searchQuery.timeFilter = timeFilter;
    }

    if (minPeakScore !== undefined) {
      searchQuery.minPeakScore = minPeakScore;
    }

    const queryRes = await axios.post<SearchQuery>(`${APP_URL}/search`, searchQuery);
    return queryRes.data;
  },
);

export const SearchLoad = createAsyncThunk('search/load', async () => {
  const queryRes = await axios.get<SearchQuery[]>(`${APP_URL}/search`);
  return queryRes.data;
});

const selectSearchState = (state: RootState) => state.search;

export const SearchSelector = createSelector([selectSearchState], (state) => {
  const selected = state.searchQueries.find((el) => el.queryId == state.selectedQuery);
  const selectedIsRunning = Boolean(selected) && selected!.queryStatus === SearchQueryStatus.RUNNING;
  const selectedHasResults = Boolean(selected?.results && selected!.results.length > 0);

  return {
    queries: state.searchQueries,
    selectedQueryId: state.selectedQuery,
    unreads: state.unreads,
    triggerLoad: state.triggerLoad,
    listLoading: Boolean(state.listLoading),
    refreshConfig: state.refreshConfig,
    searchConfig: state.searchConfig,
    selectedQuery: selected,
    suggestedTags: state.suggestedTags,
    queriesInProgress: state.searchQueries.filter((query) => query.queryStatus === SearchQueryStatus.RUNNING),
    queriesWithErrors: state.searchQueries.filter((query) => query.queryStatus === SearchQueryStatus.ERROR),
    isSelectedInProgress: Boolean(state.selectedQuery) && selectedIsRunning,
    // First run of a query: nothing to preserve, so a skeleton is safe to show.
    isSelectedInitialLoading: Boolean(state.selectedQuery) && selectedIsRunning && !selectedHasResults,
    // Re-run of a query that already has results (watch/rerun/time-filter). Results must
    // stay mounted so a fast-updating watched query does not flicker under the user.
    isSelectedRefreshing: Boolean(state.selectedQuery) && selectedIsRunning && selectedHasResults,
    isSelectedHasError:
      Boolean(state.selectedQuery) && Boolean(selected) && selected!.queryStatus === SearchQueryStatus.ERROR,
    selectedResults: state.searchQueries.reduce((acc: SearchResult[], curr: SearchQueryUI) => {
      if (curr.queryId === state.selectedQuery) {
        if (!curr || !curr.results || (curr.results && curr.results.length <= 0)) {
          return [];
        }
        // Sort only the top K by relevance, so a time sort reorders what the
        // output count shows rather than pulling in lower-ranked hits.
        acc = sortResults(curr.results.slice(0, curr.topK), curr.sortBy);
      }
      return acc;
    }, [] as SearchResult[]),
  };
});

export const SearchActions = SearchSlice.actions;
export const SearchReducers = SearchSlice.reducer;
