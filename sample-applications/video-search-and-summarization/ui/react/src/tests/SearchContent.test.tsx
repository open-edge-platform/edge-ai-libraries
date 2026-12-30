// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { render, screen, fireEvent } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import '@testing-library/jest-dom/vitest';
import { I18nextProvider } from 'react-i18next';
import { Provider } from 'react-redux';
import { configureStore } from '@reduxjs/toolkit';

import SearchContent from '../components/Search/SearchContent.tsx';
import i18n from '../utils/i18n';
import { SearchReducers } from '../redux/search/searchSlice.ts';
import { VideoReducers } from '../redux/video/videoSlice.ts';
import { UISlice } from '../redux/ui/ui.slice.ts';
import { AppView, MuxFeatures, VideosTab } from '../redux/ui/ui.model.ts';
import { StateActionStatus } from '../redux/summary/summary.ts';
import { SearchQueryUI, SearchResult, SearchQueryStatus } from '../redux/search/search.ts';

// Mock i18next
vi.mock('react-i18next', async () => ({
  ...(await vi.importActual('react-i18next')),
  useTranslation: () => ({
    t: (key: string) => key,
  }),
}));

// Mock VideoTile component
vi.mock('../../redux/search/VideoTile.tsx', () => ({
  VideoTile: ({ relevance }: any) => (
    <div className='video-tile'>
      <video controls>
        <source src='' />
      </video>
      <div className='relevance'>
        Relevance Score: {relevance !== null && relevance !== undefined ? relevance.toFixed(3) : 'N/A'}
      </div>
    </div>
  ),
}));

// Helper function to create mock SearchResult
const createMockSearchResult = (
  id: string,
  videoId: string,
  relevanceScore: number,
  timestamp: number,
): SearchResult => ({
  id: id,
  metadata: {
    bucket_name: 'test-bucket',
    clip_duration: 30,
    tags: 'test,video,content',
    date: '2024-01-01',
    date_time: '2024-01-01 10:00:00',
    day: 1,
    fps: 30,
    frames_in_clip: 900,
    hours: 10,
    id: id,
    interval_num: 1,
    minutes: 0,
    month: 1,
    seconds: 0,
    time: '10:00:00',
    timestamp: timestamp,
    total_frames: 1000,
    video: 'test-video.mp4',
    video_id: videoId,
    video_path: `/videos/${videoId}.mp4`,
    video_rel_url: `/videos/${videoId}.mp4`,
    video_remote_path: `/remote/videos/${videoId}.mp4`,
    video_url: `http://localhost/videos/${videoId}.mp4`,
    year: 2024,
    relevance_score: relevanceScore,
  },
  page_content: 'Test page content',
  type: 'video',
  video: {
    videoId: videoId,
    name: `Video ${videoId}`,
    url: `${videoId}.mp4`,
    tags: ['test', 'video'],
    createdAt: '2024-01-01T10:00:00Z',
    updatedAt: '2024-01-01T10:00:00Z',
    dataStore: {
      bucket: 'test-bucket',
      objectName: `${videoId}.mp4`,
      fileName: `${videoId}.mp4`,
    },
  },
});

// Helper function to create mock SearchQueryUI
const createMockQuery = (
  queryId: string,
  query: string,
  topK: number = 4,
  results: SearchResult[] = [],
): SearchQueryUI => ({
  queryId,
  query,
  topK,
  dbId: 1,
  watch: false,
  results,
  queryStatus: SearchQueryStatus.IDLE,
  tags: [],
  createdAt: '2024-01-01T00:00:00Z',
  updatedAt: '2024-01-01T00:00:00Z',
});

const createMockStore = (initialState: any = {}) => {
  return configureStore({
    reducer: {
      search: SearchReducers,
      videos: VideoReducers,
      ui: UISlice.reducer,
    },
    preloadedState: {
      search: {
        searchQueries: [],
        selectedQuery: null,
        unreads: [],
        triggerLoad: false,
        topK: 4,
        suggestedTags: [],
        ...initialState,
      },
      videos: {
        videos: [],
        status: StateActionStatus.READY,
      },
      ui: {
        promptEditing: null,
        selectedMux: MuxFeatures.SEARCH,
        groupByTag: false,
        showVideoGroups: false,
        view: AppView.MAIN,
        videosTab: VideosTab.VIDEOS,
        sidebarCollapsed: false,
        railOpen: true,
        showDetections: true,
      },
    },
  });
};

describe('SearchContent Component', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  const renderSearchContent = (storeState: any = {}) => {
    const store = createMockStore(storeState);
    return {
      store,
      ...render(
        <Provider store={store}>
          <I18nextProvider i18n={i18n}>
            <SearchContent />
          </I18nextProvider>
        </Provider>,
      ),
    };
  };

  describe('Basic Rendering', () => {
    it('should render no query selected message when no query is selected', () => {
      renderSearchContent();

      expect(screen.queryByText('topK')).not.toBeInTheDocument();
    });

    it('invites a first search when no query is selected', () => {
      renderSearchContent({ selectedQuery: null, searchQueries: [] });

      expect(screen.getByTestId('search-empty')).toHaveTextContent('searchEmptyTitle');
      // Search starts right on the page; there is no dialog to open.
      expect(screen.getByRole('search', { name: 'searchBarLabel' })).toBeInTheDocument();
      expect(screen.getByRole('textbox', { name: 'searchBarInputLabel' })).toHaveValue('');
      expect(document.querySelector('.cds--modal')).toBeNull();
    });

    it('should render query header when query is selected', () => {
      const mockQuery: SearchQueryUI = {
        queryId: 'query-1',
        query: 'Test Query 1',
        topK: 4,
        dbId: 1,
        watch: false,
        results: [],
        queryStatus: SearchQueryStatus.IDLE,
        tags: [],
        createdAt: '2024-01-01T00:00:00Z',
        updatedAt: '2024-01-01T00:00:00Z',
      };

      renderSearchContent({
        selectedQuery: 'query-1', // This should be the ID, not the object
        searchQueries: [mockQuery],
      });

      expect(screen.getByRole('textbox', { name: 'searchBarInputLabel' })).toHaveValue('Test Query 1');
      expect(screen.getByRole('group', { name: 'searchFiltersCurrent' })).toBeInTheDocument();
    });

    it('should render videos container when query is selected', () => {
      const mockResults: SearchResult[] = [
        createMockSearchResult('result-1', 'video-1', 0.95, 120),
        createMockSearchResult('result-2', 'video-2', 0.87, 180),
      ];

      const mockQuery = createMockQuery('query-1', 'Test Query 1', 4, mockResults);

      renderSearchContent({
        selectedQuery: 'query-1', // Query ID
        searchQueries: [mockQuery],
      });

      expect(document.querySelectorAll('video')).toHaveLength(2);
    });

    it('should assign unique keys to results sharing the same video and timestamp', () => {
      // Overlapping live-stream segments can yield duplicate video_id+timestamp
      // pairs. Duplicate React keys break reconciliation and leak orphaned tiles
      // on list changes, inflating the visible count past topK.
      const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
      const mockResults: SearchResult[] = [
        createMockSearchResult('result-1', 'video-1', 0.95, 120),
        createMockSearchResult('result-2', 'video-1', 0.87, 120),
        createMockSearchResult('result-3', 'video-1', 0.8, 120),
      ];

      const mockQuery = createMockQuery('query-1', 'Test Query 1', 4, mockResults);

      renderSearchContent({
        selectedQuery: 'query-1',
        searchQueries: [mockQuery],
      });

      expect(document.querySelectorAll('video')).toHaveLength(3);
      const duplicateKeyWarning = consoleError.mock.calls.some((args) =>
        args.some((arg) => typeof arg === 'string' && arg.includes('same key')),
      );
      expect(duplicateKeyWarning).toBe(false);
      consoleError.mockRestore();
    });
  });

  describe('Query Header', () => {
    it('shows the full query text in the search bar', () => {
      const text = 'This is a very long query title that should be displayed in the search bar';
      renderSearchContent({
        selectedQuery: 'query-1',
        searchQueries: [createMockQuery('query-1', text, 4)],
      });

      expect(screen.getByRole('textbox', { name: 'searchBarInputLabel' })).toHaveValue(text);
    });

    it('shows the result count on the Results filter', () => {
      renderSearchContent({
        selectedQuery: 'query-1',
        searchQueries: [createMockQuery('query-1', 'Test Query 1', 8)],
      });

      expect(screen.getByRole('button', { name: /^searchFilterResults/ })).toHaveTextContent('8');
    });

    it('updates topK from the Results filter', () => {
      const { store } = renderSearchContent({
        selectedQuery: 'query-1',
        searchQueries: [createMockQuery('query-1', 'Test Query 1', 5)],
      });

      fireEvent.click(screen.getByRole('button', { name: /^searchFilterResults/ }));
      const slider = screen.getByRole('slider', { name: 'searchFilterResultsTitle' });
      expect(slider).toHaveAttribute('min', '1');
      expect(slider).toHaveAttribute('max', '20');
      fireEvent.change(slider, { target: { value: '6' } });
      fireEvent.keyUp(slider, { key: 'ArrowRight' });

      expect(store.getState().search.searchQueries[0].topK).toBe(6);
    });
  });

  describe('Edge Cases', () => {
    it('should handle undefined selected query', () => {
      renderSearchContent({
        selectedQuery: null,
        searchQueries: [],
      });

      expect(screen.queryByText('topK')).not.toBeInTheDocument();
    });

    it('shows the filters the next search will use when no query is selected', () => {
      renderSearchContent({ selectedQuery: null, searchQueries: [] });

      expect(screen.getByRole('group', { name: 'searchFiltersNext' })).toBeInTheDocument();
      expect(screen.getByRole('button', { name: /^searchFilterResults/ })).toHaveTextContent('10');
    });

    it('should render tags when selectedQuery has tags', () => {
      const queryWithTags: SearchQueryUI = {
        dbId: 1,
        queryId: 'query-1',
        query: 'test query',
        queryStatus: SearchQueryStatus.IDLE,
        results: [],
        topK: 10,
        watch: false,
        tags: ['tag1', 'tag2', 'tag3'], // Query with tags
        errorMessage: undefined,
        createdAt: '2024-01-01',
        updatedAt: '2024-01-01',
      };

      renderSearchContent({
        selectedQuery: 'query-1',
        searchQueries: [queryWithTags],
      });

      // The Tags filter summarises them; its panel lists each one as checked.
      const tagsChip = screen.getByRole('button', { name: /^libColTags/ });
      expect(tagsChip).toHaveTextContent('searchFilterTagsCount');
      fireEvent.click(tagsChip);
      ['tag1', 'tag2', 'tag3'].forEach((tag) => expect(screen.getByRole('checkbox', { name: tag })).toBeChecked());
    });

    it('should not render tags when selectedQuery has no tags', () => {
      const queryWithoutTags: SearchQueryUI = {
        dbId: 1,
        queryId: 'query-1',
        query: 'test query',
        queryStatus: SearchQueryStatus.IDLE,
        results: [],
        topK: 10,
        watch: false,
        tags: [], // Empty tags array
        errorMessage: undefined,
        createdAt: '2024-01-01',
        updatedAt: '2024-01-01',
      };

      renderSearchContent({
        selectedQuery: 'query-1',
        searchQueries: [queryWithoutTags],
      });

      // Should not render tags container
      expect(screen.queryByTestId('tags-container')).not.toBeInTheDocument();
    });

    it('should render error message when selectedQuery has errorMessage', () => {
      const queryWithError: SearchQueryUI = {
        dbId: 1,
        queryId: 'query-1',
        query: 'test query',
        queryStatus: SearchQueryStatus.ERROR,
        results: [],
        topK: 10,
        watch: false,
        tags: [],
        errorMessage: 'Search failed due to network error', // Query with error
        createdAt: '2024-01-01',
        updatedAt: '2024-01-01',
      };

      renderSearchContent({
        selectedQuery: 'query-1',
        searchQueries: [queryWithError],
      });

      // Should render error message
      expect(screen.getByText('Search failed due to network error')).toBeInTheDocument();
      expect(screen.getByText('⚠️')).toBeInTheDocument(); // Error icon
    });

    it('should not render error message when selectedQuery has no errorMessage', () => {
      const queryWithoutError: SearchQueryUI = {
        dbId: 1,
        queryId: 'query-1',
        query: 'test query',
        queryStatus: SearchQueryStatus.IDLE,
        results: [],
        topK: 10,
        watch: false,
        tags: [],
        errorMessage: undefined, // No error message
        createdAt: '2024-01-01',
        updatedAt: '2024-01-01',
      };

      renderSearchContent({
        selectedQuery: 'query-1',
        searchQueries: [queryWithoutError],
      });

      // Should not render error message
      expect(screen.queryByText('⚠️')).not.toBeInTheDocument();
    });

    it('confirms a finished re-run and badges the clips it added', () => {
      const query: SearchQueryUI = {
        ...createMockQuery('query-1', 'test query', 4, [
          createMockSearchResult('r1', 'v1', 0.9, 10),
          createMockSearchResult('r2', 'v2', 0.8, 20),
        ]),
        refreshedAt: Date.now(),
        refreshDelta: { added: 1, removed: 2 },
        newResultKeys: ['v2-20'],
      };

      renderSearchContent({ selectedQuery: 'query-1', searchQueries: [query] });

      expect(screen.getByTestId('search-refresh-done')).toHaveTextContent(
        'searchRefreshDone · searchRefreshNew · searchRefreshRemoved',
      );
      expect(screen.getAllByTestId('search-result-new')).toHaveLength(1);
    });

    it('shows when the results were last updated once the confirmation has gone', () => {
      const query: SearchQueryUI = {
        ...createMockQuery('query-1', 'test query', 4, [createMockSearchResult('r1', 'v1', 0.9, 10)]),
        refreshedAt: Date.now() - 10_000,
      };

      renderSearchContent({ selectedQuery: 'query-1', searchQueries: [query] });

      expect(screen.queryByTestId('search-refresh-done')).not.toBeInTheDocument();
      expect(screen.getByTestId('search-updated-at')).toHaveTextContent('searchUpdatedJustNow');
    });

    it('dims the old results and blocks another re-run while one is running', () => {
      const query: SearchQueryUI = {
        ...createMockQuery('query-1', 'test query', 4, [createMockSearchResult('r1', 'v1', 0.9, 10)]),
        queryStatus: SearchQueryStatus.RUNNING,
      };

      const { container } = renderSearchContent({ selectedQuery: 'query-1', searchQueries: [query] });

      expect(screen.getByTestId('search-refreshing-indicator')).toHaveTextContent('searchUpdating');
      expect(container.querySelector('[aria-busy="true"].is-refreshing')).toBeInTheDocument();
      const rerun = screen.getByTestId('search-rerun');
      expect(rerun).toHaveAttribute('aria-disabled', 'true');
    });

    it('should handle refetch query button click', () => {
      const testQuery: SearchQueryUI = {
        dbId: 1,
        queryId: 'query-1',
        query: 'test query',
        queryStatus: SearchQueryStatus.ERROR, // Change to ERROR status to ensure button appears
        results: [],
        topK: 10,
        watch: false,
        tags: [],
        errorMessage: 'Network error', // Add error message
        createdAt: '2024-01-01',
        updatedAt: '2024-01-01',
      };

      renderSearchContent({
        selectedQuery: 'query-1',
        searchQueries: [testQuery],
      });

      // Find the refetch button and verify it's clickable
      const refetchButton = screen.getByRole('button', { name: 'SearchRerun' });
      expect(refetchButton).toBeInTheDocument();

      // Click the button (this covers the code path)
      fireEvent.click(refetchButton);

      // Verify button is still there after click
      expect(refetchButton).toBeInTheDocument();
    });

    it('should show placeholders while a first search is in progress', () => {
      const queryInProgress: SearchQueryUI = {
        dbId: 1,
        queryId: 'query-1',
        query: 'test query',
        queryStatus: SearchQueryStatus.RUNNING, // In progress
        results: [],
        topK: 10,
        watch: false,
        tags: [],
        errorMessage: undefined,
        createdAt: '2024-01-01',
        updatedAt: '2024-01-01',
      };

      renderSearchContent({
        selectedQuery: 'query-1',
        searchQueries: [queryInProgress],
      });

      // A first run shows placeholders in place of results
      expect(screen.getByTestId('search-results-skeleton')).toBeInTheDocument();
    });

    it('should show the error when the query has error status', () => {
      const queryWithErrorStatus: SearchQueryUI = {
        dbId: 1,
        queryId: 'query-1',
        query: 'test query',
        queryStatus: SearchQueryStatus.ERROR, // Error status
        results: [],
        topK: 10,
        watch: false,
        tags: [],
        errorMessage: 'Network error',
        createdAt: '2024-01-01',
        updatedAt: '2024-01-01',
      };

      renderSearchContent({
        selectedQuery: 'query-1',
        searchQueries: [queryWithErrorStatus],
      });

      expect(screen.getByText('searchErrorTitle')).toBeInTheDocument();
      expect(screen.getByText('Network error')).toBeInTheDocument();
    });
  });

  describe('Sort and group controls', () => {
    const query = createMockQuery('query-1', 'Test Query 1', 4, [
      createMockSearchResult('result-1', 'video-1', 0.95, 120),
    ]);

    it('sets the per-query sort and grouping from the dropdowns', () => {
      // jsdom has no scrollIntoView, which Carbon's Dropdown calls when opening.
      Element.prototype.scrollIntoView ??= vi.fn();
      const { store } = renderSearchContent({ selectedQuery: 'query-1', searchQueries: [query] });

      fireEvent.click(screen.getByText('sortRelevance'));
      fireEvent.click(screen.getByText('sortNewest'));
      expect(store.getState().search.searchQueries[0].sortBy).toBe('newest');

      fireEvent.click(screen.getByText('groupNone'));
      fireEvent.click(screen.getByText('groupCamera'));
      expect(store.getState().search.searchQueries[0].groupBy).toBe('camera');
      expect(screen.getByText('groupsByCamera')).toBeInTheDocument();
    });
  });
});
