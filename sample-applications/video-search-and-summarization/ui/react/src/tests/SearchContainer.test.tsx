// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { render, screen } from '@testing-library/react';
import { Provider } from 'react-redux';
import { describe, it, expect, vi } from 'vitest';
import '@testing-library/jest-dom';
import SearchMainContainer from '../components/Search/SearchContainer';
import store from '../redux/store';

vi.mock('../components/Search/SearchContent', () => ({
  default: () => <div data-testid='search-content'>Search Content Component</div>,
}));

describe('SearchMainContainer Component', () => {
  // The query list moved to the app sidebar, which is shown on every page.
  it('renders the search results page', () => {
    render(
      <Provider store={store}>
        <SearchMainContainer />
      </Provider>,
    );

    expect(screen.getByTestId('search-content')).toBeInTheDocument();
  });
});
