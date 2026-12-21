// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { SyntheticEvent, useState, type FC } from 'react';
import styled from 'styled-components';

import { UISummaryState } from '../../redux/summary/summary.ts';
import { IconButton, InlineLoading } from '@carbon/react';
import { TrashCan, WarningFilled } from '@carbon/icons-react';
import { useTranslation } from 'react-i18next';
import PopupModal from '../PopupModal/PopupModal.tsx';
import { NotificationSeverity, notify } from '../Notification/notify.ts';
import { useAppDispatch } from '../../redux/store.ts';
import { SummaryRemove } from '../../redux/summary/summarySlice.ts';

const SidebarWrapper = styled.div`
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
  /* The title is the row's keyboard target; a click anywhere on the row opens it too. */
  .text-container {
    flex: 1 1 auto;
    min-width: 0;
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
    padding: 0.5rem 0;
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

  &.running .text-container {
    color: var(--oep-primary);
  }

  .failed-indicator {
    display: inline-flex;
    flex: 0 0 auto;
    margin-left: 0.5rem;
    color: var(--oep-error);
  }

  .running-indicator {
    display: inline-flex;
    flex: 0 0 auto;
    margin-left: 0.5rem;

    .cds--inline-loading {
      min-height: auto;
    }
  }
`;

interface SidebarItemWithSelect extends UISummaryState {
  selected: boolean;
  /** Chunking, captioning or the final summary is still running. */
  running?: boolean;
  /** Ingestion or the final summary failed; `lastError` says why. */
  failed?: boolean;
}

export interface SummarySideBarItemProps {
  item: SidebarItemWithSelect;
  onClick?: () => void;
}

export const SummarySideBarItem: FC<SummarySideBarItemProps> = ({ item, onClick }) => {
  const { t } = useTranslation();

  const dispatch = useAppDispatch();

  const [showDeleteModal, setShowDeleteModal] = useState(false);

  const handleDeleteClick = (e: SyntheticEvent) => {
    e.stopPropagation();
    setShowDeleteModal(true);
  };

  const handleDeleteConfirm = async () => {
    setShowDeleteModal(false);
    try {
      await dispatch(SummaryRemove(item.stateId)).unwrap();
      notify(t('summaryDeleteSuccess'), NotificationSeverity.SUCCESS);
    } catch {
      notify(t('summaryDeleteFailed'), NotificationSeverity.ERROR);
    }
  };

  const handleDeleteCancel = () => {
    setShowDeleteModal(false);
  };

  return (
    <>
      <SidebarWrapper
        onClick={() => {
          if (onClick) {
            onClick();
          }
        }}
        className={(item.selected ? 'selected ' : '') + (item.running ? 'running' : '')}
        data-testid={`summary-item-${item.stateId}`}
      >
        <button
          type='button'
          className='text-container'
          title={item.title}
          aria-current={item.selected ? 'page' : undefined}
        >
          {item.title}
        </button>
        {item.running && (
          <span className='running-indicator' data-testid={`summary-running-${item.stateId}`}>
            <InlineLoading status='active' description='' aria-label={t('summaryRunning')} />
          </span>
        )}
        {item.failed && (
          <span
            className='failed-indicator'
            title={item.lastError || t('pipelineErrorTitle')}
            data-testid={`summary-failed-${item.stateId}`}
          >
            <WarningFilled size={16} aria-label={t('pipelineErrorTitle')} />
          </span>
        )}
        <IconButton align='left' kind='ghost' onClick={handleDeleteClick} label={t('deleteSummaryLabel')}>
          <TrashCan />
        </IconButton>
      </SidebarWrapper>

      {showDeleteModal && (
        <PopupModal
          open={showDeleteModal}
          onOpen={setShowDeleteModal}
          headingMsg={t('deleteSummary')}
          primaryButtonText={t('delete')}
          secondaryButtonText={t('cancel')}
          onSubmit={handleDeleteConfirm}
          onClose={handleDeleteCancel}
        >
          <p>
            {t('thisWillDelete')}
            <strong>{item.title}</strong>.
          </p>
        </PopupModal>
      )}
    </>
  );
};

export default SummarySideBarItem;
