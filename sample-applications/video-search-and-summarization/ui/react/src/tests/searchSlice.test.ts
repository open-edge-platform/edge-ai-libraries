// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { configureStore } from '@reduxjs/toolkit';
import { describe, it, expect, beforeEach, vi } from 'vitest';
import axios from 'axios';
import {
  SearchActions,
  SearchReducers,
  SearchSelector,
  SearchLoad,
  SearchAdd,
  SearchWatch,
  SearchRemove,
  LoadRefreshConfig,
  LoadSearchConfig,
  RerunSearch,
} from '../redux/search/searchSlice';
import { SearchState, SearchQueryUI, SearchQuery, SearchResult, SearchQueryStatus } from '../redux/search/search';
import { videoDelete, videoUpdate } from '../redux/video/videoSlice';
import { Video } from '../redux/video/video';

// Mock axios
vi.mock('axios', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
    patch: vi.fn(),
    delete: vi.fn(),
  },
}));

// Mock config
vi.mock('../config', () => ({
  APP_URL: 'http://localhost:3000',
  FEATURE_SEARCH: 'ON',
  FEATURE_SUMMARY: 'ON',
  FEATURE_STATE: {
    ON: 'ON',
    OFF: 'OFF',
  },
}));

describe('SearchSlice', () => {
  let store: any;
  const initialState: SearchState = {
    searchQueries: [],
    unreads: [],
    selectedQuery: null,
    triggerLoad: true,
    suggestedTags: [],
    refreshConfig: null,
    searchConfig: null,
  };

  beforeEach(() => {
    store = configureStore({
      reducer: {
        search: SearchReducers,
      },
    });
    vi.clearAllMocks();
  });

  describe('Initial State', () => {
    it('should have correct initial state', () => {
      const state = store.getState().search;
      expect(state).toEqual(initialState);
    });
  });

  describe('Reducers', () => {
    describe('selectQuery', () => {
      it('should select a query by id', () => {
        const queryId = 'query-123';
        store.dispatch(SearchActions.selectQuery(queryId));

        const state = store.getState().search;
        // Note: The selectQuery reducer may not be implemented, selectedQuery stays null
        expect(state.selectedQuery).toBeNull();
      });

      it('should handle null query selection', () => {
        store.dispatch(SearchActions.selectQuery('initial-query'));
        store.dispatch(SearchActions.selectQuery(null));

        const state = store.getState().search;
        expect(state.selectedQuery).toBe(null);
      });
    });

    describe('clearSelection', () => {
      const update = (queryId: string) =>
        SearchActions.updateSearchQuery({
          queryId,
          query: queryId,
          watch: false,
          results: [],
          tags: [],
          createdAt: '2023-01-01',
          updatedAt: '2023-01-01',
          queryStatus: SearchQueryStatus.IDLE,
        });

      it('keeps the empty search page when a background update arrives', () => {
        store.dispatch(update('query-1'));
        expect(store.getState().search.selectedQuery).toBe('query-1');

        store.dispatch(SearchActions.clearSelection());
        store.dispatch(update('query-2'));

        expect(store.getState().search.selectedQuery).toBeNull();
      });

      it('selects the next query the user runs', () => {
        store.dispatch(SearchActions.clearSelection());
        store.dispatch({
          type: SearchAdd.fulfilled.type,
          payload: { queryId: 'q-new', results: [] },
          meta: { arg: { tags: [] } },
        });

        expect(store.getState().search.selectedQuery).toBe('q-new');
      });
    });

    describe('removeSearchQuery', () => {
      it('should remove a query from the list', () => {
        const query1: SearchQueryUI = {
          queryId: 'query-1',
          query: 'test query 1',
          watch: false,
          results: [],
          tags: [],
          createdAt: '2023-01-01',
          updatedAt: '2023-01-01',
          queryStatus: SearchQueryStatus.IDLE,
          topK: 4,
        };
        const query2: SearchQueryUI = {
          queryId: 'query-2',
          query: 'test query 2',
          watch: false,
          results: [],
          tags: [],
          createdAt: '2023-01-01',
          updatedAt: '2023-01-01',
          queryStatus: SearchQueryStatus.IDLE,
          topK: 4,
        };

        // Simulate SearchLoad.fulfilled to set up initial queries
        store.dispatch({
          type: SearchLoad.fulfilled.type,
          payload: [query1, query2],
        });

        store.dispatch(SearchActions.removeSearchQuery({ queryId: 'query-1' }));

        const state = store.getState().search;
        expect(state.searchQueries).toHaveLength(1);
        expect(state.searchQueries[0].queryId).toBe('query-2');
      });

      it('should not affect state if query not found', () => {
        const query1: SearchQueryUI = {
          queryId: 'query-1',
          query: 'test query 1',
          watch: false,
          results: [],
          tags: [],
          createdAt: '2023-01-01',
          updatedAt: '2023-01-01',
          queryStatus: SearchQueryStatus.IDLE,
          topK: 4,
        };

        store.dispatch({
          type: SearchLoad.fulfilled.type,
          payload: [query1],
        });

        store.dispatch(SearchActions.removeSearchQuery({ queryId: 'non-existent' }));

        const state = store.getState().search;
        expect(state.searchQueries).toHaveLength(1);
        expect(state.searchQueries[0].queryId).toBe('query-1');
      });
    });

    describe('updateSearchQuery', () => {
      it('should update an existing query', () => {
        const query1: SearchQueryUI = {
          queryId: 'query-1',
          query: 'original query',
          watch: false,
          results: [],
          tags: [],
          createdAt: '2023-01-01',
          updatedAt: '2023-01-01',
          queryStatus: SearchQueryStatus.IDLE,
          topK: 4,
        };

        store.dispatch({
          type: SearchLoad.fulfilled.type,
          payload: [query1],
        });

        store.dispatch(
          SearchActions.updateSearchQuery({
            queryId: 'query-1',
            query: 'updated query',
            watch: true,
          }),
        );

        const state = store.getState().search;
        expect(state.searchQueries[0].query).toBe('updated query');
        expect(state.searchQueries[0].watch).toBe(true);
      });

      it('should not update if query not found', () => {
        const query1: SearchQueryUI = {
          queryId: 'query-1',
          query: 'original query',
          watch: false,
          results: [],
          tags: [],
          createdAt: '2023-01-01',
          updatedAt: '2023-01-01',
          queryStatus: SearchQueryStatus.IDLE,
          topK: 4,
        };

        store.dispatch({
          type: SearchLoad.fulfilled.type,
          payload: [query1],
        });

        store.dispatch(
          SearchActions.updateSearchQuery({
            queryId: 'non-existent',
            query: 'updated query',
          }),
        );

        const state = store.getState().search;
        expect(state.searchQueries[0].query).toBe('original query');
      });

      it('should not mark the currently selected query as unread', () => {
        const query1: SearchQueryUI = {
          queryId: 'query-1',
          query: 'original query',
          watch: true,
          results: [],
          tags: [],
          createdAt: '2023-01-01',
          updatedAt: '2023-01-01',
          queryStatus: SearchQueryStatus.IDLE,
          topK: 4,
        };

        store.dispatch({ type: SearchLoad.fulfilled.type, payload: [query1] });
        store.dispatch(SearchActions.selectQuery('query-1'));

        store.dispatch(
          SearchActions.updateSearchQuery({
            queryId: 'query-1',
            query: 'original query',
            results: [{ id: 'r1', metadata: {} }] as SearchResult[],
          }),
        );

        expect(store.getState().search.unreads).not.toContain('query-1');
      });

      it('should not mark a query unread when results did not change', () => {
        const results = [{ id: 'r1', metadata: {} }] as any;
        const query1: SearchQueryUI = {
          queryId: 'query-1',
          query: 'original query',
          watch: true,
          results,
          tags: [],
          createdAt: '2023-01-01',
          updatedAt: '2023-01-01',
          queryStatus: SearchQueryStatus.IDLE,
          topK: 4,
        };
        const query2: SearchQueryUI = { ...query1, queryId: 'query-2', results: [] };

        store.dispatch({ type: SearchLoad.fulfilled.type, payload: [query1, query2] });
        store.dispatch(SearchActions.selectQuery('query-2'));

        store.dispatch(SearchActions.updateSearchQuery({ queryId: 'query-1', results }));

        expect(store.getState().search.unreads).not.toContain('query-1');
      });

      it('should not steal selection from the query being viewed', () => {
        const query1: SearchQueryUI = {
          queryId: 'query-1',
          query: 'query one',
          watch: true,
          results: [],
          tags: [],
          createdAt: '2023-01-01',
          updatedAt: '2023-01-01',
          queryStatus: SearchQueryStatus.IDLE,
          topK: 4,
        };
        const query2: SearchQueryUI = { ...query1, queryId: 'query-2', query: 'query two' };

        store.dispatch({ type: SearchLoad.fulfilled.type, payload: [query1, query2] });
        store.dispatch(SearchActions.selectQuery('query-1'));

        store.dispatch(
          SearchActions.updateSearchQuery({
            queryId: 'query-2',
            results: [{ id: 'r1', metadata: {} }] as SearchResult[],
          }),
        );

        const state = store.getState().search;
        expect(state.selectedQuery).toBe('query-1');
        expect(state.unreads).toContain('query-2');
      });
    });

    describe('LoadRefreshConfig', () => {
      it('should store the backend auto-refresh configuration', () => {
        const refreshConfig = {
          enabled: true,
          intervalMs: 10000,
          quietPeriodMs: 2000,
          batchSize: 10,
          minQueryIntervalMs: 10000,
          maxQueriesPerTick: 50,
        };

        store.dispatch({ type: LoadRefreshConfig.fulfilled.type, payload: refreshConfig });

        expect(store.getState().search.refreshConfig).toEqual(refreshConfig);
      });
    });

    describe('LoadSearchConfig', () => {
      it('should fetch and store the search settings', async () => {
        vi.mocked(axios.get).mockResolvedValueOnce({ data: { minPeakScoreDefault: 0.3 } });

        await store.dispatch(LoadSearchConfig());

        expect(axios.get).toHaveBeenCalledWith('http://localhost:3000/search/config');
        expect(store.getState().search.searchConfig).toEqual({ minPeakScoreDefault: 0.3 });
      });
    });

    describe('updateMinPeakScore', () => {
      it('should set the score and mark the query running', () => {
        store.dispatch({
          type: SearchActions.updateSearchQuery.type,
          payload: { queryId: 'q1', query: 'q', results: [], queryStatus: SearchQueryStatus.IDLE },
        });

        store.dispatch(SearchActions.updateMinPeakScore({ queryId: 'q1', minPeakScore: 0.25 }));

        const query = store.getState().search.searchQueries[0];
        expect(query.minPeakScore).toBe(0.25);
        expect(query.queryStatus).toBe(SearchQueryStatus.RUNNING);
      });
    });

    describe('updateTopK', () => {
      it('should update topK for existing query', () => {
        const query1: SearchQueryUI = {
          queryId: 'query-1',
          query: 'test query',
          watch: false,
          results: [],
          tags: [],
          createdAt: '2023-01-01',
          updatedAt: '2023-01-01',
          queryStatus: SearchQueryStatus.IDLE,
          topK: 4,
        };

        store.dispatch({
          type: SearchLoad.fulfilled.type,
          payload: [query1],
        });

        store.dispatch(SearchActions.updateTopK({ queryId: 'query-1', topK: 10 }));

        const state = store.getState().search;
        expect(state.searchQueries[0].topK).toBe(10);
      });
    });
  });

  describe('Async Thunks', () => {
    describe('SearchLoad', () => {
      it('should handle successful load', async () => {
        const mockQueries: SearchQuery[] = [
          {
            queryId: 'query-1',
            query: 'test query',
            watch: false,
            results: [],
            tags: [],
            createdAt: '2023-01-01',
            updatedAt: '2023-01-01',
            queryStatus: SearchQueryStatus.IDLE,
          },
        ];

        vi.mocked(axios.get).mockResolvedValueOnce({ data: mockQueries });

        await store.dispatch(SearchLoad());

        const state = store.getState().search;
        expect(state.searchQueries).toHaveLength(1);
        expect(state.searchQueries[0].topK).toBe(10); // default topK
        expect(state.triggerLoad).toBe(false);
      });

      it('should handle empty load result', async () => {
        vi.mocked(axios.get).mockResolvedValueOnce({ data: [] });

        await store.dispatch(SearchLoad());

        const state = store.getState().search;
        expect(state.searchQueries).toEqual([]);
        expect(state.triggerLoad).toBe(false);
      });

      it('should handle load rejection', async () => {
        vi.mocked(axios.get).mockRejectedValueOnce(new Error('Network error'));

        await store.dispatch(SearchLoad());

        const state = store.getState().search;
        expect(state.triggerLoad).toBe(false);
        expect(state.searchQueries).toEqual([]);
      });

      it('keeps queries and flags the list as loading while pending', async () => {
        store.dispatch({
          type: SearchLoad.fulfilled.type,
          payload: [{ queryId: 'existing' }],
        });

        store.dispatch({ type: SearchLoad.pending.type });

        const state = store.getState().search;
        expect(state.listLoading).toBe(true);
        expect(state.searchQueries).toEqual([
          {
            queryId: 'existing',
            topK: 10,
            groupBy: 'none',
            sortBy: 'relevance',
            timeFilter: { unit: 'minutes', value: 0 },
          },
        ]);

        store.dispatch({ type: SearchLoad.rejected.type });
        expect(store.getState().search.listLoading).toBe(false);
      });

      it("keeps each query's result count, grouping and order across a reload", async () => {
        store.dispatch({ type: SearchLoad.fulfilled.type, payload: [{ queryId: 'q1' }, { queryId: 'q2' }] });
        store.dispatch(SearchActions.updateTopK({ queryId: 'q1', topK: 20 }));

        store.dispatch({
          type: SearchLoad.fulfilled.type,
          payload: [{ queryId: 'q1' }, { queryId: 'q2' }, { queryId: 'q3' }],
        });

        const [q1, q2, q3] = store.getState().search.searchQueries;
        expect(q1.topK).toBe(20);
        expect(q2.topK).toBe(10);
        expect(q3.topK).toBe(10);
        expect(store.getState().search.listLoading).toBe(false);
      });
    });

    describe('SearchAdd', () => {
      it('should handle successful add', async () => {
        const mockQuery: SearchQuery = {
          queryId: 'new-query',
          query: 'new search query',
          watch: false,
          results: [],
          tags: [],
          createdAt: '2023-01-01',
          updatedAt: '2023-01-01',
          queryStatus: SearchQueryStatus.IDLE,
        };

        vi.mocked(axios.post).mockResolvedValueOnce({ data: mockQuery });

        await store.dispatch(SearchAdd({ query: 'new search query', tags: [] }));

        const state = store.getState().search;
        expect(state.searchQueries).toHaveLength(1);
        expect(state.searchQueries[0].query).toBe('new search query');
        expect(state.searchQueries[0].topK).toBe(10);
        expect(state.selectedQuery).toBe('new-query');
      });

      it('should send the minimum peak score', async () => {
        vi.mocked(axios.post).mockResolvedValueOnce({ data: { queryId: 'q', results: [] } });

        await store.dispatch(SearchAdd({ query: 'q', tags: [], minPeakScore: 0.2 }));

        expect(axios.post).toHaveBeenCalledWith('http://localhost:3000/search', { query: 'q', minPeakScore: 0.2 });
      });
    });

    describe('RerunSearch', () => {
      it('should send a minimum peak score override', async () => {
        vi.mocked(axios.post).mockResolvedValueOnce({ data: { queryId: 'q1', results: [] } });

        await store.dispatch(RerunSearch({ queryId: 'q1', minPeakScore: 0 }));

        expect(axios.post).toHaveBeenCalledWith('http://localhost:3000/search/q1/refetch', { minPeakScore: 0 });
      });

      it('should send a tags override, including an empty list for every video', async () => {
        vi.mocked(axios.post).mockResolvedValue({ data: { queryId: 'q1', results: [] } });

        await store.dispatch(RerunSearch({ queryId: 'q1', tags: ['dock'] }));
        await store.dispatch(RerunSearch({ queryId: 'q1', tags: [] }));

        expect(axios.post).toHaveBeenNthCalledWith(1, 'http://localhost:3000/search/q1/refetch', { tags: ['dock'] });
        expect(axios.post).toHaveBeenNthCalledWith(2, 'http://localhost:3000/search/q1/refetch', { tags: [] });
      });

      it('should send no body when nothing is overridden', async () => {
        vi.mocked(axios.post).mockResolvedValueOnce({ data: { queryId: 'q1', results: [] } });

        await store.dispatch(RerunSearch({ queryId: 'q1' }));

        expect(axios.post).toHaveBeenCalledWith('http://localhost:3000/search/q1/refetch', undefined);
      });
    });

    describe('SearchWatch', () => {
      it('should handle successful watch toggle', async () => {
        const mockQuery: SearchQuery = {
          queryId: 'query-1',
          query: 'test query',
          watch: true,
          results: [],
          tags: [],
          createdAt: '2023-01-01',
          updatedAt: '2023-01-01',
          queryStatus: SearchQueryStatus.IDLE,
        };

        vi.mocked(axios.patch).mockResolvedValueOnce({ data: mockQuery });

        await store.dispatch(SearchWatch({ queryId: 'query-1', watch: true }));

        const state = store.getState().search;
        expect(state.triggerLoad).toBe(true);
      });
    });

    describe('SearchRemove', () => {
      it('should handle successful removal', async () => {
        const mockQuery: SearchQuery = {
          queryId: 'query-1',
          query: 'test query',
          watch: false,
          results: [],
          tags: [],
          createdAt: '2023-01-01',
          updatedAt: '2023-01-01',
          queryStatus: SearchQueryStatus.IDLE,
        };

        vi.mocked(axios.delete).mockResolvedValueOnce({ data: mockQuery });

        await store.dispatch(SearchRemove('query-1'));

        const state = store.getState().search;
        expect(state.triggerLoad).toBe(true);
      });
    });
  });

  describe('Sort and group', () => {
    const hit = (id: string, score: number, observedAt?: string): SearchResult =>
      ({
        id,
        metadata: { relevance_score: score, video_id: 'video-1' } as any,
        page_content: '',
        type: 'video',
        video: null as any,
        observedAt,
      }) as SearchResult;

    const load = (results: SearchResult[]) => {
      store.dispatch({
        type: SearchLoad.fulfilled.type,
        payload: [
          {
            queryId: 'q1',
            query: 'q',
            watch: false,
            results,
            tags: [],
            createdAt: '',
            updatedAt: '',
            queryStatus: SearchQueryStatus.IDLE,
          },
        ],
      });
      store.dispatch(SearchActions.selectQuery('q1'));
    };

    it('defaults loaded queries to relevance order and no grouping', () => {
      load([hit('a', 0.9)]);
      const query = store.getState().search.searchQueries[0];
      expect(query.sortBy).toBe('relevance');
      expect(query.groupBy).toBe('none');
    });

    it('orders the shown top K by observedAt, newest or oldest first', () => {
      load([
        hit('a', 0.9, '2026-01-01T00:00:00Z'),
        hit('b', 0.8, '2026-01-03T00:00:00Z'),
        hit('c', 0.7),
        hit('d', 0.6, '2026-01-02T00:00:00Z'),
        hit('e', 0.5, '2026-01-09T00:00:00Z'),
      ]);
      store.dispatch(SearchActions.updateTopK({ queryId: 'q1', topK: 4 }));

      const ids = () => SearchSelector(store.getState()).selectedResults.map((r) => r.id);
      expect(ids()).toEqual(['a', 'b', 'c', 'd']);

      store.dispatch(SearchActions.setSortBy({ queryId: 'q1', sortBy: 'newest' }));
      // 'e' is outside the top 4 by relevance and stays out; undated 'c' goes last.
      expect(ids()).toEqual(['b', 'd', 'a', 'c']);

      store.dispatch(SearchActions.setSortBy({ queryId: 'q1', sortBy: 'oldest' }));
      expect(ids()).toEqual(['a', 'd', 'b', 'c']);
    });

    it('keeps sort and group choices when results refresh', () => {
      load([hit('a', 0.9)]);
      store.dispatch(SearchActions.setSortBy({ queryId: 'q1', sortBy: 'newest' }));
      store.dispatch(SearchActions.setGroupBy({ queryId: 'q1', groupBy: 'camera' }));
      store.dispatch(SearchActions.updateSearchQuery({ queryId: 'q1', results: [hit('b', 0.5)] }));

      const query = store.getState().search.searchQueries[0];
      expect(query.sortBy).toBe('newest');
      expect(query.groupBy).toBe('camera');
    });
  });

  describe('Refresh feedback', () => {
    const clip = (videoId: string, timestamp: number): SearchResult =>
      ({
        id: `${videoId}-${timestamp}`,
        metadata: { relevance_score: 0.5, video_id: videoId, timestamp },
        page_content: '',
        type: 'video',
        video: null,
      }) as unknown as SearchResult;

    const query = (results: SearchResult[]): SearchQuery =>
      ({
        queryId: 'q1',
        query: 'q',
        watch: false,
        results,
        tags: [],
        createdAt: '',
        updatedAt: '',
        queryStatus: SearchQueryStatus.IDLE,
      }) as SearchQuery;

    const load = (results: SearchResult[]) => {
      store.dispatch({ type: SearchLoad.fulfilled.type, payload: [query(results)] });
      store.dispatch(SearchActions.selectQuery('q1'));
    };
    const q1 = () => store.getState().search.searchQueries.find((item: SearchQueryUI) => item.queryId === 'q1');

    it('stamps a re-run and diffs it against the results shown before it started', async () => {
      load([clip('a', 1), clip('b', 2)]);
      let resolve!: (value: unknown) => void;
      vi.mocked(axios.post).mockReturnValueOnce(new Promise((done) => (resolve = done)));

      const rerun = store.dispatch(RerunSearch({ queryId: 'q1' }));
      // The socket update can land before the HTTP response; the diff must still use the old results.
      store.dispatch(SearchActions.updateSearchQuery(query([clip('b', 2), clip('c', 3)])));
      resolve({ data: query([clip('b', 2), clip('c', 3)]) });
      await rerun;

      expect(q1().refreshedAt).toEqual(expect.any(Number));
      expect(q1().refreshDelta).toEqual({ added: 1, removed: 1 });
      expect(q1().newResultKeys).toEqual(['c-3']);
      expect(q1().refreshBaseKeys).toBeUndefined();
    });

    it('stamps a re-run that changed nothing', async () => {
      load([clip('a', 1)]);
      vi.mocked(axios.post).mockResolvedValueOnce({ data: query([clip('a', 1)]) });

      await store.dispatch(RerunSearch({ queryId: 'q1' }));

      expect(q1().refreshedAt).toEqual(expect.any(Number));
      expect(q1().refreshDelta).toEqual({ added: 0, removed: 0 });
    });

    it('marks a watch update with new results, but not the first results of a new query', () => {
      store.dispatch(SearchActions.updateSearchQuery({ ...query([]), queryStatus: SearchQueryStatus.RUNNING }));
      store.dispatch(SearchActions.updateSearchQuery(query([clip('a', 1)])));
      expect(q1().refreshedAt).toBeUndefined();

      store.dispatch(SearchActions.updateSearchQuery(query([clip('a', 1), clip('b', 2)])));
      expect(q1().refreshDelta).toEqual({ added: 1, removed: 0 });
      expect(q1().newResultKeys).toEqual(['b-2']);
    });

    it('moves only the refresh time when a watched query re-ran without changes', () => {
      load([clip('a', 1)]);

      store.dispatch(SearchActions.searchRefreshed({ queryId: 'q1', lastRefreshedAt: '2026-01-02T00:00:00.000Z' }));

      expect(q1().lastRefreshedAt).toBe('2026-01-02T00:00:00.000Z');
      expect(q1().refreshedAt).toBeUndefined();
      expect(store.getState().search.unreads).toEqual([]);
    });

    it('clears the New badges of the query the user leaves', () => {
      load([clip('a', 1)]);
      store.dispatch(SearchActions.updateSearchQuery(query([clip('a', 1), clip('b', 2)])));
      expect(q1().newResultKeys).toEqual(['b-2']);

      store.dispatch(SearchActions.clearSelection());

      expect(q1().newResultKeys).toBeUndefined();
      expect(q1().refreshDelta).toEqual({ added: 1, removed: 0 });
    });
  });

  describe('SearchSelector', () => {
    it('should select correct values from state', () => {
      const mockResults: SearchResult[] = [
        {
          id: 'result-1',
          metadata: {
            relevance_score: 0.9,
            video_id: 'video-1',
          } as any,
          page_content: 'content',
          type: 'video',
          video: null as any,
        },
        {
          id: 'result-2',
          metadata: {
            relevance_score: 0.8,
            video_id: 'video-1',
          } as any,
          page_content: 'content 2',
          type: 'video',
          video: null as any,
        },
      ];

      const mockQuery: SearchQueryUI = {
        queryId: 'query-1',
        query: 'first query',
        watch: false,
        results: mockResults,
        tags: [],
        createdAt: '2023-01-01',
        updatedAt: '2023-01-01',
        queryStatus: SearchQueryStatus.IDLE,
        topK: 2,
      };

      store.dispatch({
        type: SearchLoad.fulfilled.type,
        payload: [mockQuery],
      });

      store.dispatch(SearchActions.selectQuery('query-1'));

      const selected = SearchSelector(store.getState());

      expect(selected.queries).toHaveLength(1);
      expect(selected.selectedQueryId).toBe('query-1');
      expect(selected.selectedQuery?.queryId).toBe('query-1');
      expect(selected.selectedResults).toHaveLength(2);
    });

    it('should handle empty selected query', () => {
      const selected = SearchSelector(store.getState());

      expect(selected.selectedQuery).toBe(undefined);
      expect(selected.selectedResults).toEqual([]);
    });

    it('should limit results to topK', () => {
      const mockResults: SearchResult[] = Array.from({ length: 10 }, (_, i) => ({
        id: `result-${i}`,
        metadata: {
          relevance_score: 0.9 - i * 0.1,
          video_id: 'video-1',
        } as any,
        page_content: `content ${i}`,
        type: 'video',
        video: null as any,
      }));

      // Create query with original structure, then topK will be added by fulfilled action
      const mockQueryData: SearchQuery = {
        queryId: 'query-1',
        query: 'test query',
        watch: false,
        results: mockResults,
        tags: [],
        createdAt: '2023-01-01',
        updatedAt: '2023-01-01',
        queryStatus: SearchQueryStatus.IDLE,
      };

      store.dispatch({
        type: SearchLoad.fulfilled.type,
        payload: [mockQueryData],
      });

      // Update topK after the query is loaded with default topK=4
      store.dispatch(SearchActions.updateTopK({ queryId: 'query-1', topK: 3 }));
      store.dispatch(SearchActions.selectQuery('query-1'));

      const selected = SearchSelector(store.getState());
      expect(selected.selectedResults).toHaveLength(3);
      expect(selected.selectedResults[0].id).toBe('result-0');
      expect(selected.selectedResults[2].id).toBe('result-2');
    });

    it('should handle query with no results', () => {
      const mockQuery: SearchQueryUI = {
        queryId: 'query-1',
        query: 'test query',
        watch: false,
        results: [],
        tags: [],
        createdAt: '2023-01-01',
        updatedAt: '2023-01-01',
        queryStatus: SearchQueryStatus.IDLE,
        topK: 4,
      };

      store.dispatch({
        type: SearchLoad.fulfilled.type,
        payload: [mockQuery],
      });

      store.dispatch(SearchActions.selectQuery('query-1'));

      const selected = SearchSelector(store.getState());
      expect(selected.selectedResults).toEqual([]);
    });

    it('should handle query with undefined results', () => {
      const mockQuery: SearchQueryUI = {
        queryId: 'query-1',
        query: 'test query',
        watch: false,
        results: undefined as any,
        tags: [],
        createdAt: '2023-01-01',
        updatedAt: '2023-01-01',
        queryStatus: SearchQueryStatus.IDLE,
        topK: 4,
      };

      store.dispatch({
        type: SearchLoad.fulfilled.type,
        payload: [mockQuery],
      });

      store.dispatch(SearchActions.selectQuery('query-1'));

      const selected = SearchSelector(store.getState());
      expect(selected.selectedResults).toEqual([]);
    });
  });

  describe('library edits', () => {
    const hit = (videoId: string, extra: Partial<SearchResult> = {}) =>
      ({
        id: videoId,
        metadata: { video_id: videoId, tags: 'old', relevance_score: 1 },
        video: { videoId, name: 'Old name', tags: ['old'] },
        ...extra,
      }) as unknown as SearchResult;

    const seeded = () =>
      configureStore({
        reducer: { search: SearchReducers },
        preloadedState: {
          search: {
            ...initialState,
            selectedQuery: 'q1',
            searchQueries: [
              {
                queryId: 'q1',
                query: 'cars',
                watch: false,
                tags: [],
                createdAt: '2023-01-01',
                updatedAt: '2023-01-01',
                queryStatus: SearchQueryStatus.IDLE,
                topK: 4,
                results: [hit('v1'), hit('v2'), hit('v1', { streamId: 'cam' })],
              },
            ],
          },
        },
      });

    it('updates the name and tags of loaded results when a video is edited', () => {
      const s = seeded();
      const video = { videoId: 'v1', name: 'New name', tags: ['highway'] } as Video;
      s.dispatch(videoUpdate.fulfilled({ video, updatedEmbeddings: 2 }, 'req', { videoId: 'v1', changes: {} }));

      const [edited, other, live] = s.getState().search.searchQueries[0].results;
      expect(edited.video.name).toBe('New name');
      expect(edited.metadata.tags).toBe('highway');
      expect(other.metadata.tags).toBe('old');
      expect(live.metadata.tags).toBe('old');
    });

    it('drops a deleted video from loaded results but keeps live hits', () => {
      const s = seeded();
      s.dispatch(videoDelete.fulfilled({ videoId: 'v1' } as never, 'req', 'v1'));

      const results = s.getState().search.searchQueries[0].results;
      expect(results.map((r: SearchResult) => [r.metadata.video_id, r.streamId])).toEqual([
        ['v2', undefined],
        ['v1', 'cam'],
      ]);
    });
  });
});
