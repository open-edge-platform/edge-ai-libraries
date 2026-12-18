// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { FC, SyntheticEvent, useState } from 'react';
import styled from 'styled-components';
import { Checkbox, IconButton, InlineLoading } from '@carbon/react';
import { TrashCan } from '@carbon/icons-react';
import { useTranslation } from 'react-i18next';
import { useAppDispatch } from '../../redux/store';
import { NotificationSeverity, notify } from '../Notification/notify';
import PopupModal from '../PopupModal/PopupModal';
import { SearchRemove, SearchSelector, SearchWatch } from '../../redux/search/searchSlice';
import { useAppSelector } from '../../redux/store';
import { SearchQuery, SearchQueryStatus } from '../../redux/search/search';

const SidebarItemWrapper = styled.div`
  display: flex;
  flex-flow: row nowrap;
  position: relative;
  min-height: 2.25rem;
  margin-bottom: 2px;
  background-color: transparent;
  font-size: 0.875rem;

  padding: 0 0.5rem 0 0.75rem;
  cursor: pointer;
  transition:
    background-color 0.3s,
    color 0.3s;
  display: flex;
  align-items: center;
  justify-content: space-between;

  border-radius: var(--oep-radius-sm);
  border-right: 4px solid transparent;

  /* Checkbox, spinner and delete button keep their intrinsic size; only the
     query body absorbs the shrinking. */
  > *:not(.query-body) {
    flex: 0 0 auto;
  }

  /* Owns the row's flexible space so the query text and its metadata never
     compete for width. Without this the meta (nowrap, min-width: auto) holds
     its full size while the query text collapses to nothing. */
  .query-body {
    display: flex;
    flex-flow: column nowrap;
    flex: 1 1 auto;
    min-width: 0;
    overflow: hidden;
    /* The sidebar inherits line-height: 1, which clips descenders (g, y, p). */
    line-height: 1.25;
  }

  .query-thumb {
    width: 1.5rem;
    height: 1.5rem;
    margin-right: 0.5rem;
    border-radius: var(--oep-radius-sm);
    border: 1px solid var(--oep-border);
    object-fit: cover;
  }

  /* The query text is the row's keyboard target; a click anywhere on the row opens it too. */
  .text-container {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
    padding: 0;
    border: 0;
    background: none;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;

    &:focus-visible {
      outline: 2px solid var(--oep-focus);
      outline-offset: 2px;
      border-radius: 2px;
    }
  }

  .refresh-meta {
    font-size: 0.75rem;
    color: var(--oep-muted-foreground);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .refresh-meta.error-meta {
    color: var(--oep-error);
  }

  /* New results: bold text and a dot, but no background, so only the open query looks selected. */
  &.unread .text-container {
    font-weight: 600;
    color: var(--oep-foreground);
  }

  .unread-dot {
    width: 0.5rem;
    height: 0.5rem;
    margin-left: 0.5rem;
    border-radius: 50%;
    background: var(--oep-primary);
  }

  &.error {
    /* border-color: var(--oep-error); */
    background-color: var(--oep-error-tint);

    .text-container {
      color: var(--oep-error);
      font-weight: 500;
    }

    &::before {
      content: '⚠ ';
      color: var(--oep-error);
      font-weight: bold;
      margin-right: 4px;
    }
  }

  &.running {
    .text-container {
      color: var(--oep-primary);
    }
  }

  .running-indicator {
    display: inline-flex;
    align-items: center;
    flex: 0 0 auto;
    margin-left: 0.5rem;
  }

  &:hover {
    background-color: var(--oep-sidebar-accent);
  }

  &.selected {
    background-color: var(--oep-background);
    font-weight: 600;
    box-shadow: var(--oep-shadow-sm);
  }

  &.selected::after {
    content: '';
    position: absolute;
    left: 0;
    top: 0.5rem;
    bottom: 0.5rem;
    width: 3px;
    border-radius: 2px;
    background: var(--oep-primary);
  }

  &:focus-visible {
    outline: 2px solid var(--oep-focus);
    outline-offset: -2px;
  }
`;

export interface SearchSidebarItemProps {
  selected: boolean;
  item: SearchQuery;
  isUnread: boolean;
  onClick?: () => void;
}

export const SearchSidebarItem: FC<SearchSidebarItemProps> = ({ item, selected, isUnread, onClick }) => {
  const { t } = useTranslation();

  const dispatch = useAppDispatch();
  const { refreshConfig } = useAppSelector(SearchSelector);

  const [showDeleteModal, setShowDeleteModal] = useState(false);
  const hasError = item.queryStatus === SearchQueryStatus.ERROR;
  // Image searches have no text query; show a descriptive label instead.
  const displayLabel = item.query || (item.image ? t('searchByImage') : '');
  const isRunning = item.queryStatus === SearchQueryStatus.RUNNING;

  // Watched queries are refreshed by the backend on a fixed cadence, and only
  // when new embeddings were indexed since the previous refresh.
  const autoRefreshEnabled = refreshConfig?.enabled !== false;
  const refreshSeconds = Math.round((refreshConfig?.intervalMs ?? 0) / 1000);

  const watchHint = !autoRefreshEnabled
    ? t('autoRefreshUnavailable')
    : item.watch
      ? refreshSeconds > 0
        ? t('autoRefreshEnabledHint', { seconds: refreshSeconds })
        : t('autoRefreshLabel')
      : t('autoRefreshDisabledHint');

  const lastRefreshedLabel = item.lastRefreshedAt
    ? t('autoRefreshLastUpdated', {
        time: new Date(item.lastRefreshedAt).toLocaleTimeString(),
      })
    : t('autoRefreshNeverUpdated');

  const handleCheckboxChange = (checked: boolean) => {
    if (checked) {
      dispatch(SearchWatch({ queryId: item.queryId, watch: true }));
    } else {
      dispatch(SearchWatch({ queryId: item.queryId, watch: false }));
    }
  };

  const handleDeleteClick = (e: SyntheticEvent) => {
    e.stopPropagation();
    setShowDeleteModal(true);
  };

  const handleDeleteConfirm = async () => {
    setShowDeleteModal(false);
    try {
      await dispatch(SearchRemove(item.queryId)).unwrap();
      notify(t('queryDeleteSuccess'), NotificationSeverity.SUCCESS);
    } catch {
      notify(t('queryDeleteFailure'), NotificationSeverity.ERROR);
    }
  };

  const handleDeleteCancel = () => {
    setShowDeleteModal(false);
  };

  return (
    <>
      <SidebarItemWrapper
        className={
          (selected ? 'selected ' : '') +
          (isUnread ? 'unread ' : '') +
          (isRunning ? 'running ' : '') +
          (hasError ? 'error' : '')
        }
        onClick={onClick}
      >
        <Checkbox
          checked={item.watch}
          disabled={!autoRefreshEnabled}
          onChange={(_, { checked }) => {
            handleCheckboxChange(checked);
          }}
          labelText=''
          aria-label={t('autoRefreshLabel')}
          title={watchHint}
          id={`${item.queryId}-sync`}
        />

        {item.image && <img className='query-thumb' src={item.image} alt='' data-testid='query-thumb' />}

        <span className='query-body'>
          <button
            type='button'
            className='text-container'
            title={hasError && item.errorMessage ? item.errorMessage : displayLabel}
            aria-current={selected ? 'page' : undefined}
            aria-describedby={isUnread ? `${item.queryId}-unread` : undefined}
          >
            {displayLabel}
          </button>

          {hasError && item.errorMessage && (
            <span className='refresh-meta error-meta' title={item.errorMessage}>
              {item.errorMessage}
            </span>
          )}

          {!hasError && item.watch && autoRefreshEnabled && !isRunning && (
            <span className='refresh-meta' title={watchHint}>
              {lastRefreshedLabel}
            </span>
          )}
        </span>

        {isUnread && !isRunning && (
          <span className='unread-dot' id={`${item.queryId}-unread`} role='img' aria-label={t('searchNewResults')} />
        )}

        {isRunning && (
          <span className='running-indicator' data-testid={`search-running-${item.queryId}`}>
            <InlineLoading status='active' description='' aria-label={t('searchRunning')} />
          </span>
        )}

        <IconButton kind='ghost' label={t('queryDeleteLabel')} autoAlign onClick={handleDeleteClick}>
          <TrashCan />
        </IconButton>
      </SidebarItemWrapper>

      {showDeleteModal && (
        <PopupModal
          open={showDeleteModal}
          onOpen={setShowDeleteModal}
          headingMsg={t('queryDelete')}
          primaryButtonText={t('delete')}
          secondaryButtonText={t('cancel')}
          onSubmit={handleDeleteConfirm}
          onClose={handleDeleteCancel}
        >
          <p>
            {t('thisWillDelete')}
            <strong>{`${displayLabel}`}</strong>.
          </p>
        </PopupModal>
      )}
    </>
  );
};
