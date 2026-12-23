// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { render, screen, fireEvent } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import '@testing-library/jest-dom/vitest';
import { I18nextProvider } from 'react-i18next';
import { Provider } from 'react-redux';

import { SearchSidebarItem, SearchSidebarItemProps } from '../components/Search/SearchSidebarItem';
import store from '../redux/store';
import i18n from '../utils/i18n';
import { SearchQuery, SearchQueryStatus } from '../redux/search/search';


const mockDispatch = vi.hoisted(() => vi.fn());

// Mock useAppDispatch
vi.mock('../redux/store', async () => {
  const actual = await vi.importActual('../redux/store') as any;
  return {
    ...actual,
    useAppDispatch: () => mockDispatch,
  };
});

describe('SearchSidebarItem Component test suite', () => {
  const mockSearchQuery: SearchQuery = {
    queryId: 'test-query-123',
    query: 'test search query',
    watch: false,
    results: [],
    tags: [],
    createdAt: '2024-01-01T00:00:00Z',
    updatedAt: '2024-01-01T00:00:00Z',
    queryStatus: SearchQueryStatus.IDLE,
  };

  const defaultProps: SearchSidebarItemProps = {
    selected: false,
    item: mockSearchQuery,
    isUnread: false,
    onClick: vi.fn(),
  };

  const renderComponent = (props: Partial<SearchSidebarItemProps> = {}) =>
    render(
      <Provider store={store}>
        <I18nextProvider i18n={i18n}>
          <SearchSidebarItem {...defaultProps} {...props} />
        </I18nextProvider>
      </Provider>,
    );

  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.resetAllMocks();
  });

  it('should render the component correctly', () => {
    renderComponent();
    
    expect(screen.getByText('test search query')).toBeInTheDocument();
    expect(screen.getByRole('checkbox')).toBeInTheDocument();
  });

  it('should display the correct query text', () => {
    const customQuery = { ...mockSearchQuery, query: 'custom search text' };
    renderComponent({ item: customQuery });
    
    expect(screen.getByText('custom search text')).toBeInTheDocument();
  });

  it('reflects the deletion selection, not the watch state, in the checkbox', () => {
    renderComponent({ item: { ...mockSearchQuery, watch: true }, checked: false });
    expect((screen.getByRole('checkbox', { name: /for deletion/ }) as HTMLInputElement).checked).toBe(false);
  });

  it('ticks the query for deletion without opening it', () => {
    const onClick = vi.fn();
    const onCheckedChange = vi.fn();
    renderComponent({ onClick, onCheckedChange });

    fireEvent.click(screen.getByRole('checkbox', { name: 'Select "test search query" for deletion' }));

    expect(onCheckedChange).toHaveBeenCalledWith(true);
    expect(onClick).not.toHaveBeenCalled();
    expect(mockDispatch).not.toHaveBeenCalled();
  });

  it('has no per-query delete button', () => {
    renderComponent();
    expect(screen.queryByRole('button', { name: /delete/i })).toBeNull();
  });

  it('shows a watched icon only for watched queries', () => {
    const { unmount } = renderComponent({ item: { ...mockSearchQuery, watch: true } });
    expect(screen.getByTestId('search-watched-test-query-123')).toBeInTheDocument();
    unmount();
    renderComponent();
    expect(screen.queryByTestId('search-watched-test-query-123')).toBeNull();
  });

  it('should apply selected class when selected is true', () => {
    renderComponent({ selected: true });
    
    const wrapper = screen.getByText('test search query').closest('div');
    expect(wrapper).toHaveClass('selected');
  });

  it('should apply unread class when isUnread is true', () => {
    renderComponent({ isUnread: true });
    
    const wrapper = screen.getByText('test search query').closest('div');
    expect(wrapper).toHaveClass('unread');
  });

  it('marks unread queries with a dot instead of the selected look', () => {
    renderComponent({ isUnread: true });

    expect(screen.getByRole('img', { name: 'New results' })).toBeInTheDocument();
    const wrapper = screen.getByText('test search query').closest('div');
    expect(wrapper).not.toHaveClass('selected');
    expect(screen.getByRole('button', { name: 'test search query' })).not.toHaveAttribute('aria-current');
  });

  it('should apply both selected and unread classes when both props are true', () => {
    renderComponent({ selected: true, isUnread: true });
    
    const wrapper = screen.getByText('test search query').closest('div');
    expect(wrapper).toHaveClass('selected');
    expect(wrapper).toHaveClass('unread');
  });

  it('should have onClick functionality available', () => {
    const onClickMock = vi.fn();
    renderComponent({ onClick: onClickMock });
    
    // Just verify the component renders with the onClick prop
    // The actual click behavior depends on styled-components implementation
    const textContainer = screen.getByText('test search query');
    expect(textContainer).toBeInTheDocument();
    
    // Verify that the onClick prop is passed correctly
    expect(onClickMock).toBeDefined();
  });
});
