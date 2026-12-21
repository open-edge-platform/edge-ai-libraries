// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Button, IconButton } from '@carbon/react';
import { Close, Renew, TrashCan } from '@carbon/react/icons';
import { FC, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import styled from 'styled-components';
import { useAppDispatch, useAppSelector } from '../../redux/store';
import { SearchSidebarItem } from './SearchSidebarItem';
import { SearchLoad, SearchRemove, SearchSelector } from '../../redux/search/searchSlice';
import { openQuery } from '../../redux/navigation';
import { NotificationSeverity, notify } from '../Notification/notify';
import PopupModal from '../PopupModal/PopupModal';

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

// Shown under the heading once a query is ticked: the count and the bulk actions.
const SelectionBar = styled.div`
  display: flex;
  align-items: center;
  gap: 0.25rem;
  margin: 0 0.5rem 0.25rem;
  padding: 0.125rem 0.25rem 0.125rem 0.625rem;
  border-radius: var(--oep-radius-sm);
  background: var(--oep-sidebar-accent);
  font-size: 0.75rem;
  font-weight: 500;
  color: var(--oep-foreground);

  .selection-count {
    flex: 1 1 auto;
    white-space: nowrap;
  }
`;

const DeleteList = styled.ul`
  margin: 0.5rem 0 0;
  padding-left: 1.75rem;
  max-height: 12rem;
  overflow-y: auto;
  list-style: disc outside;

  li {
    list-style: inherit;
  }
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

  // Queries ticked for deletion. Ids of queries that are gone (deleted here or
  // elsewhere) drop out so the count always matches the visible ticks.
  const [checkedIds, setCheckedIds] = useState<string[]>([]);
  const [showDeleteModal, setShowDeleteModal] = useState(false);
  const checkedQueries = useMemo(
    () => queries.filter((query) => checkedIds.includes(query.queryId)),
    [queries, checkedIds],
  );
  const checkedCount = checkedQueries.length;

  const setChecked = (queryId: string, checked: boolean) =>
    setCheckedIds((ids) =>
      checked ? [...ids.filter((id) => id !== queryId), queryId] : ids.filter((id) => id !== queryId),
    );

  const handleDeleteConfirm = async () => {
    setShowDeleteModal(false);
    const targets = checkedQueries.map((query) => query.queryId);
    const outcomes = await Promise.allSettled(targets.map((queryId) => dispatch(SearchRemove(queryId)).unwrap()));
    const failed = targets.filter((_, index) => outcomes[index].status === 'rejected');
    const deleted = targets.length - failed.length;
    // Queries that could not be deleted stay ticked so the user can retry.
    setCheckedIds(failed);
    if (deleted > 0) notify(t('queryDeleteManySuccess', { count: deleted }), NotificationSeverity.SUCCESS);
    if (failed.length > 0) notify(t('queryDeleteManyFailure', { count: failed.length }), NotificationSeverity.ERROR);
  };

  // Every query is listed, including ones that are still running, errored, or came
  // back empty. A freshly created query has no results yet, and hiding it left the
  // user with a selected-but-invisible entry.
  const sidebarList = queries.map((curr) => (
    <SearchSidebarItem
      item={curr}
      selected={active && selectedQueryId === curr.queryId}
      key={curr.queryId}
      isUnread={unreads.includes(curr.queryId)}
      checked={checkedIds.includes(curr.queryId)}
      onCheckedChange={(checked) => setChecked(curr.queryId, checked)}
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
        {checkedCount > 0 && (
          <SelectionBar data-testid='search-selection-actions'>
            <span className='selection-count' aria-live='polite'>
              {t('queriesSelected', { count: checkedCount })}
            </span>
            <IconButton
              kind='ghost'
              size='sm'
              label={t('queryClearSelection')}
              autoAlign
              onClick={() => setCheckedIds([])}
            >
              <Close />
            </IconButton>
            <Button
              kind='danger--ghost'
              size='sm'
              renderIcon={TrashCan}
              aria-label={t('queryDeleteSelected', { count: checkedCount })}
              data-testid='search-delete-selected'
              onClick={() => setShowDeleteModal(true)}
            >
              {t('delete')}
            </Button>
          </SelectionBar>
        )}
        {queriesInProgress.length > 0 && (
          <Navigation>
            <span className='spacer'></span>
            <span>{t('AddingSearches', { count: queriesInProgress.length })}</span>
          </Navigation>
        )}
        <ScrollableContainer>{sidebarList}</ScrollableContainer>
      </SidebarContainer>

      {showDeleteModal && (
        <PopupModal
          open={showDeleteModal}
          onOpen={setShowDeleteModal}
          headingMsg={t('queryDeleteMany', { count: checkedCount })}
          primaryButtonText={t('delete')}
          secondaryButtonText={t('cancel')}
          onSubmit={handleDeleteConfirm}
          onClose={() => setShowDeleteModal(false)}
        >
          <p>{t('queryDeleteManyIntro')}</p>
          <DeleteList>
            {checkedQueries.map((query) => (
              <li key={query.queryId}>
                <strong>{query.query || (query.image ? t('searchByImage') : query.queryId)}</strong>
              </li>
            ))}
          </DeleteList>
        </PopupModal>
      )}
    </>
  );
};

export default SearchSidebar;
