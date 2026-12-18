// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { IconButton } from '@carbon/react';
import { Renew } from '@carbon/react/icons';
import { FC } from 'react';
import { useTranslation } from 'react-i18next';
import styled from 'styled-components';
import { useAppDispatch, useAppSelector } from '../../redux/store';
import { SearchSidebarItem } from './SearchSidebarItem';
import { SearchLoad, SearchSelector } from '../../redux/search/searchSlice';
import { openQuery } from '../../redux/navigation';

// Lives in the app sidebar's recents area; shrinks and scrolls when it shares it with summaries.
const SidebarContainer = styled.section`
  display: flex;
  flex-direction: column;
  flex: 0 1 auto;
  min-height: 0;
`;

// Spins the refresh icon while the list reloads.
const RefreshButton = styled.span`
  &.is-loading svg {
    animation: vss-search-refresh-spin 0.9s linear infinite;
  }

  @keyframes vss-search-refresh-spin {
    to {
      transform: rotate(360deg);
    }
  }

  @media (prefers-reduced-motion: reduce) {
    &.is-loading svg {
      animation: none;
    }
  }
`;

export const Navigation = styled.div`
  padding: 0.5rem 0.5rem 0.25rem 1.125rem;
  font-size: 0.6875rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--oep-muted-foreground);
  display: flex;
  flex-flow: row nowrap;
  align-items: center;
  justify-content: flex-start;
  white-space: nowrap;
`;

const ScrollableContainer = styled.div`
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 0 0.5rem 0.25rem;
`;

export const StyledIconButton = styled(IconButton)`
  font-size: var(--icon-size);
`;

export interface SearchSidebarProps {
  /** Highlights the selected query only while the Search page is showing. */
  active?: boolean;
}

export const SearchSidebar: FC<SearchSidebarProps> = ({ active = true }) => {
  const { queries, selectedQueryId, unreads, queriesInProgress, listLoading } = useAppSelector(SearchSelector);

  const { t } = useTranslation();

  const dispatch = useAppDispatch();

  // Every query is listed, including ones that are still running, errored, or came
  // back empty. A freshly created query has no results yet, and hiding it left the
  // user with a selected-but-invisible entry.
  const sidebarList = queries.map((curr) => (
    <SearchSidebarItem
      item={curr}
      selected={active && selectedQueryId === curr.queryId}
      key={curr.queryId}
      isUnread={unreads.includes(curr.queryId)}
      onClick={() => {
        dispatch(openQuery(curr.queryId));
      }}
    />
  ));

  return (
    <>
      <SidebarContainer data-tour='previous-searches' aria-labelledby='recent-searches-heading'>
        <Navigation>
          <span id='recent-searches-heading'>{t('Queries')}</span>
          <span className='spacer'></span>
          <RefreshButton className={listLoading ? 'is-loading' : undefined} data-testid='search-list-refresh'>
            <IconButton
              kind='ghost'
              label={listLoading ? t('searchListRefreshing') : t('Refetch')}
              autoAlign
              aria-busy={listLoading}
              onClick={() => {
                if (!listLoading) void dispatch(SearchLoad());
              }}
              size='sm'
            >
              <Renew />
            </IconButton>
          </RefreshButton>
        </Navigation>
        {queriesInProgress.length > 0 && (
          <Navigation>
            <span className='spacer'></span>
            <span>{t('AddingSearches', { count: queriesInProgress.length })}</span>
          </Navigation>
        )}
        <ScrollableContainer>{sidebarList}</ScrollableContainer>
      </SidebarContainer>
    </>
  );
};

export default SearchSidebar;
