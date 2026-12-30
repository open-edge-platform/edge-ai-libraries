// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import '@testing-library/jest-dom/vitest';
import { I18nextProvider } from 'react-i18next';
import { Provider } from 'react-redux';
import axios from 'axios';
import { ReactElement } from 'react';

import { SearchHome, SearchResultsDock, SearchResultsHeader } from '../components/Search/SearchEntry';
import { SearchQueryUI } from '../redux/search/search';
import { AppView, MuxFeatures, SettingsTab } from '../redux/ui/ui.model';
import i18n from '../utils/i18n';
import {
  createSearchQuery,
  createSearchResult,
  createSearchState,
  createTestStore,
  createUiState,
  TestStateOverrides,
} from './testUtils';

vi.mock('axios', () => ({
  default: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));

vi.mock('../config', async () => ({
  ...(await vi.importActual<object>('../config')),
  APP_URL: 'http://localhost:3000',
}));

const REFETCH_URL = 'http://localhost:3000/search/q1/refetch';

const query = (overrides: Partial<SearchQueryUI> = {}) =>
  createSearchQuery({ queryId: 'q1', query: 'red car', minPeakScore: 0, topK: 4, ...overrides });

const renderWith = (ui: ReactElement, overrides: TestStateOverrides = {}) => {
  const store = createTestStore({
    ...overrides,
    search: createSearchState({
      suggestedTags: ['dock', 'yard'],
      searchConfig: { minPeakScoreDefault: 0 },
      defaultTopK: 10,
      ...overrides.search,
    }),
  });
  render(
    <Provider store={store}>
      <I18nextProvider i18n={i18n}>{ui}</I18nextProvider>
    </Provider>,
  );
  return store;
};

const renderDock = (q: SearchQueryUI) =>
  renderWith(<SearchResultsDock query={q} />, { search: { searchQueries: [q], selectedQuery: q.queryId } });

const openChip = (name: RegExp) => fireEvent.click(screen.getByRole('button', { name }));

beforeEach(() => {
  vi.mocked(axios.get).mockResolvedValue({ data: [] });
  // The server does not know the client-side result count.
  vi.mocked(axios.post).mockImplementation(async (_url, body) => {
    const data: Partial<SearchQueryUI> = query(body as Partial<SearchQueryUI>);
    delete data.topK;
    return { data };
  });
});

afterEach(() => {
  vi.clearAllMocks();
});

describe('Filters on an open search', () => {
  it('re-runs the search as soon as weak matches are hidden', async () => {
    renderDock(query());
    openChip(/^Min\. peak score/);
    await act(async () => {
      fireEvent.click(screen.getByRole('switch', { name: 'Hide weak matches' }));
    });
    expect(axios.post).toHaveBeenCalledTimes(1);
    expect(axios.post).toHaveBeenCalledWith(REFETCH_URL, { minPeakScore: 0.2 });
  });

  it('re-runs the search once the score slider is released, not while it moves', async () => {
    renderDock(query({ minPeakScore: 0.2 }));
    openChip(/^Min\. peak score/);
    const slider = screen.getByRole('slider', { name: 'Minimum peak score slider' });
    fireEvent.change(slider, { target: { value: '0.35' } });
    fireEvent.change(slider, { target: { value: '0.4' } });
    expect(axios.post).not.toHaveBeenCalled();

    await act(async () => {
      fireEvent.keyUp(slider, { key: 'ArrowRight' });
    });
    expect(axios.post).toHaveBeenCalledTimes(1);
    expect(axios.post).toHaveBeenCalledWith(REFETCH_URL, { minPeakScore: 0.4 });
  });

  it('applies a typed score with up to 3 decimals on Enter and rejects anything else', async () => {
    renderDock(query({ minPeakScore: 0.2 }));
    openChip(/^Min\. peak score/);
    const field = screen.getByRole('textbox', { name: 'Minimum peak score value' });

    fireEvent.change(field, { target: { value: '0.1234' } });
    fireEvent.keyDown(field, { key: 'Enter' });
    expect(field).toHaveAttribute('aria-invalid', 'true');
    expect(screen.getByRole('alert')).toHaveTextContent('at most 3 decimals');
    expect(axios.post).not.toHaveBeenCalled();

    fireEvent.change(field, { target: { value: '0.333' } });
    await act(async () => {
      fireEvent.keyDown(field, { key: 'Enter' });
    });
    expect(axios.post).toHaveBeenCalledTimes(1);
    expect(axios.post).toHaveBeenCalledWith(REFETCH_URL, { minPeakScore: 0.333 });
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('applies a typed date window only when it is confirmed', async () => {
    renderDock(query({ timeFilter: { value: 2, unit: 'hours' } }));
    openChip(/^Date added/);
    const input = screen.getByRole('textbox', { name: 'Time value' });
    fireEvent.change(input, { target: { value: '12' } });
    expect(axios.post).not.toHaveBeenCalled();

    await act(async () => {
      fireEvent.keyDown(input, { key: 'Enter' });
    });
    expect(axios.post).toHaveBeenCalledTimes(1);
    expect(axios.post).toHaveBeenCalledWith(REFETCH_URL, { timeFilter: { value: 12, unit: 'hours' } });
  });

  it('flags an invalid date window instead of applying it', () => {
    renderDock(query({ timeFilter: { value: 2, unit: 'hours' } }));
    openChip(/^Date added/);
    const input = screen.getByRole('textbox', { name: 'Time value' });
    fireEvent.change(input, { target: { value: '0' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(axios.post).not.toHaveBeenCalled();
  });

  it('batches quick tag picks into one re-run that saves the tags', async () => {
    const store = renderDock(query());
    openChip(/^Tags/);
    fireEvent.click(screen.getByRole('checkbox', { name: 'dock' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'yard' }));
    expect(axios.post).not.toHaveBeenCalled();

    await waitFor(() => expect(axios.post).toHaveBeenCalledTimes(1));
    expect(axios.post).toHaveBeenCalledWith(REFETCH_URL, { tags: ['dock', 'yard'] });
    expect(store.getState().search.searchQueries[0].tags).toEqual(['dock', 'yard']);
  });

  it('changes the result count without re-running the search', () => {
    const store = renderDock(query());
    openChip(/^Results/);
    const slider = screen.getByRole('slider', { name: 'Results to show' });
    fireEvent.change(slider, { target: { value: '8' } });
    fireEvent.keyUp(slider, { key: 'ArrowRight' });
    expect(store.getState().search.searchQueries[0].topK).toBe(8);
    expect(axios.post).not.toHaveBeenCalled();
  });

  it('resets only the filters that differ from the defaults', async () => {
    const store = renderDock(query({ minPeakScore: 0.3, tags: ['dock'], topK: 10 }));
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Reset filters' }));
    });
    expect(axios.post).toHaveBeenCalledTimes(1);
    expect(axios.post).toHaveBeenCalledWith(REFETCH_URL, { minPeakScore: 0, tags: [] });
    expect(store.getState().search.searchQueries[0].topK).toBe(10);
  });

  it('re-runs the same wording and starts a new search for new wording', async () => {
    renderDock(query({ minPeakScore: 0.3 }));
    const input = screen.getByRole('textbox', { name: 'Search query' });
    expect(input).toHaveValue('red car');

    await act(async () => {
      fireEvent.submit(input.closest('form')!);
    });
    expect(axios.post).toHaveBeenLastCalledWith(REFETCH_URL, undefined);

    fireEvent.change(input, { target: { value: 'blue van' } });
    await act(async () => {
      fireEvent.submit(input.closest('form')!);
    });
    expect(axios.post).toHaveBeenLastCalledWith('http://localhost:3000/search', {
      query: 'blue van',
      minPeakScore: 0.3,
      timeFilter: null,
    });
  });
});

describe('Search image', () => {
  it('shows the image of an image search beside the bar and opens it full size', () => {
    renderDock(query({ query: '', image: 'data:image/png;base64,AA' }));
    const tile = screen.getByRole('button', { name: 'Show the search image full size' });
    expect(tile.querySelector('img')).toHaveAttribute('src', 'data:image/png;base64,AA');

    fireEvent.click(tile);
    expect(screen.getByRole('img', { name: 'Search image' })).toHaveAttribute('src', 'data:image/png;base64,AA');
  });

  it('downloads the search image from the full-size view', () => {
    renderDock(query({ query: '', image: 'data:image/jpeg;base64,AA' }));
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      expect(this.href).toBe('data:image/jpeg;base64,AA');
      expect(this.download).toBe('search-image.jpg');
    });
    fireEvent.click(screen.getByRole('button', { name: 'Show the search image full size' }));
    fireEvent.click(screen.getByRole('button', { name: 'Download' }));
    expect(click).toHaveBeenCalledTimes(1);
    click.mockRestore();
  });

  it('shows no image tile for a text search', () => {
    renderDock(query());
    expect(screen.queryByTestId('search-query-image')).toBeNull();
  });
});

describe('Empty search page', () => {
  it('starts a search with the filters picked on the page', async () => {
    const store = renderWith(<SearchHome />);
    openChip(/^Date added/);
    fireEvent.click(screen.getByRole('button', { name: '24 h' }));

    fireEvent.change(screen.getByRole('textbox', { name: 'Search query' }), { target: { value: 'forklift' } });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    });

    expect(axios.post).toHaveBeenCalledWith('http://localhost:3000/search', {
      query: 'forklift',
      timeFilter: { value: 24, unit: 'hours' },
      minPeakScore: 0,
    });
    expect(store.getState().ui.selectedMux).toBe(MuxFeatures.SEARCH);
    expect(store.getState().search.selectedQuery).toBe('q1');
  });

  it('offers a reset once a filter is changed', () => {
    renderWith(<SearchHome />);
    expect(screen.getByText('Filters start from your defaults')).toBeInTheDocument();
    openChip(/^Date added/);
    fireEvent.click(screen.getByRole('button', { name: '7 d' }));

    fireEvent.click(screen.getByRole('button', { name: 'Reset filters' }));
    expect(screen.getByText('Filters start from your defaults')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Date added/ })).toHaveTextContent('Any time');
  });

  it('links to the search defaults in Settings', () => {
    const store = renderWith(<SearchHome />, { ui: createUiState() });
    fireEvent.click(screen.getByRole('button', { name: 'Change defaults in Settings' }));
    expect(store.getState().ui.view).toBe(AppView.SETTINGS);
    expect(store.getState().ui.settingsTab).toBe(SettingsTab.PIPELINE);
  });

  it('opens a recent search', () => {
    const store = renderWith(<SearchHome />, {
      search: {
        searchQueries: [
          query({ queryId: 'old', query: 'forklift', createdAt: '2026-01-01T00:00:00Z' }),
          query({ queryId: 'new', query: 'person', createdAt: '2026-01-02T00:00:00Z' }),
          query({ queryId: 'img', query: '', image: 'data:image/png;base64,AA' }),
        ],
      },
    });
    const recent = screen.getByRole('group', { name: 'Recent searches' });
    expect(recent).toHaveTextContent(/person.*forklift/);
    fireEvent.click(screen.getByRole('button', { name: 'forklift' }));
    expect(store.getState().search.selectedQuery).toBe('old');
  });
});

describe('Results header', () => {
  it('sorts the open search and re-runs it on demand', async () => {
    const store = renderWith(<SearchResultsHeader />, {
      search: { searchQueries: [query()], selectedQuery: 'q1' },
    });
    openChip(/^Sort/);
    fireEvent.click(screen.getByRole('radio', { name: 'Newest first' }));
    expect(store.getState().search.searchQueries[0].sortBy).toBe('newest');

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Re-run search' }));
    });
    expect(axios.post).toHaveBeenCalledWith(REFETCH_URL, undefined);
  });

  it('toggles detection highlights only when results carry a peak frame', () => {
    const detected = createSearchResult({ metadata: { best_frame_info: { timestamp: 2, is_detected_crop: false } } });
    const store = renderWith(<SearchResultsHeader />, {
      ui: createUiState({ showDetections: true }),
      search: { searchQueries: [query({ results: [detected] })], selectedQuery: 'q1' },
    });
    const toggle = screen.getByRole('button', { name: 'Detections On' });
    expect(toggle).toHaveAttribute('aria-pressed', 'true');
    expect(toggle).toHaveClass('is-set');

    fireEvent.click(toggle);
    expect(store.getState().ui.showDetections).toBe(false);
    expect(toggle).toHaveAccessibleName('Detections Off');
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
    expect(toggle).not.toHaveClass('is-set');
    expect(window.localStorage.getItem('vss-show-detections')).toBe('false');
    window.localStorage.removeItem('vss-show-detections');
  });

  it('hides the detections toggle for results without a peak frame', () => {
    renderWith(<SearchResultsHeader />, {
      search: { searchQueries: [query({ results: [createSearchResult()] })], selectedQuery: 'q1' },
    });
    expect(screen.queryByTestId('detections-toggle')).toBeNull();
  });

  it('watches the open search from the header and reverts if the server refuses', async () => {
    const store = renderWith(<SearchResultsHeader />, {
      search: { searchQueries: [query({ watch: false })], selectedQuery: 'q1' },
    });
    const toggle = screen.getByTestId('search-watch-toggle');
    expect(toggle).toHaveAccessibleName('Watch Off');

    vi.mocked(axios.patch).mockResolvedValueOnce({ data: query({ watch: true }) });
    await act(async () => {
      fireEvent.click(toggle);
    });
    expect(axios.patch).toHaveBeenCalledWith('http://localhost:3000/search/q1/watch', { watch: true });
    expect(store.getState().search.searchQueries[0].watch).toBe(true);
    expect(toggle).toHaveAccessibleName('Watch On');
    expect(toggle).toHaveAttribute('aria-pressed', 'true');

    vi.mocked(axios.patch).mockRejectedValueOnce(new Error('boom'));
    await act(async () => {
      fireEvent.click(toggle);
    });
    expect(store.getState().search.searchQueries[0].watch).toBe(true);
    expect(toggle).toHaveAccessibleName('Watch On');
  });

  it('does not change watch when automatic refresh is off on the deployment', () => {
    const store = renderWith(<SearchResultsHeader />, {
      search: {
        searchQueries: [query({ watch: false })],
        selectedQuery: 'q1',
        refreshConfig: {
          enabled: false,
          intervalMs: 10000,
          quietPeriodMs: 0,
          batchSize: 10,
          minQueryIntervalMs: 0,
          maxQueriesPerTick: 50,
        },
      },
    });
    const toggle = screen.getByTestId('search-watch-toggle');
    expect(toggle).toHaveAttribute('aria-disabled', 'true');
    expect(toggle).toHaveAttribute('title', 'Automatic refresh is disabled on this deployment');

    fireEvent.click(toggle);
    expect(axios.patch).not.toHaveBeenCalled();
    expect(store.getState().search.searchQueries[0].watch).toBe(false);
  });
});
