// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { useEffect, useState, type FC } from 'react';
import { useTranslation } from 'react-i18next';
import styled from 'styled-components';
import { Button } from '@carbon/react';
import PromptInputModal from '../Modals/PromptInputModal.tsx';
import { FEATURE_SEARCH, FEATURE_SUMMARY } from '../../config.ts';
import SummarizeModal from '../VideoActions/SummarizeModal';
import VideoEmbeddingModal from '../VideoActions/VideoEmbeddingModal';
import { useAppDispatch, useAppSelector } from '../../redux/store.ts';
import { videosLoad } from '../../redux/video/videoSlice.ts';
import { FEATURE_STATE } from '../../utils/constant.ts';
import { LoadTags } from '../../redux/search/searchSlice.ts';
import { UIActions, uiSelector } from '../../redux/ui/ui.slice.ts';
import { AppView, MuxFeatures } from '../../redux/ui/ui.model.ts';

const StyledHeader = styled.header`
  display: flex;
  align-items: center;
  gap: 0.75rem;
  width: 100%;
  min-height: 3.75rem;
  color: var(--oep-foreground);
  background-color: var(--oep-background);
  border-bottom: 1px solid var(--oep-border);
  padding: 0.5rem 1rem;
  flex: none;
  position: sticky;
  top: 0;
  z-index: 1;

  .cds--btn {
    min-block-size: 2.25rem;
    block-size: 2.25rem;
    padding-block: 0;
    align-items: center;
    /* Carbon reserves right padding for an icon; this button has none. */
    padding-inline: 1rem;
    justify-content: center;
  }

  .vss-topbar__title {
    margin: 0;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-family: var(--oep-font-sans);
    font-size: 1rem;
    font-weight: 600;
    letter-spacing: -0.01em;

    /* Focus lands here only programmatically (to announce a new view), so
       there is nothing to operate and no ring is needed. */
    &:focus,
    &:focus-visible {
      outline: none;
    }
  }
`;

export const Icon = styled.div`
  margin-right: 0.5rem;
  padding-bottom: 1px;
  font-weight: 100;
  font-size: 1.5rem;
`;

export const TitleContainer = styled.div`
  display: flex;
  align-items: center;
  font-size: 1.2rem;
  font-weight: 400;

  .mr-8 {
    margin-right: 8px;
  }
`;

const Navbar: FC = () => {
  const [showSummarizeModal, setShowSummarizeModal] = useState(false);
  const [showEmbeddingModal, setShowEmbeddingModal] = useState(false);
  const { t } = useTranslation();

  const dispatch = useAppDispatch();
  const { view, selectedMux } = useAppSelector(uiSelector);

  useEffect(() => {
    dispatch(videosLoad());
  }, []);

  const pageTitle =
    view === AppView.VIDEOS
      ? t('libTitle')
      : view === AppView.SETTINGS
        ? t('settingsTitle')
        : selectedMux === MuxFeatures.SEARCH
          ? t('search')
          : t('navSummaries');

  const getVideoUploadAction = () => {
    const hasSearch = FEATURE_SEARCH == FEATURE_STATE.ON;
    const hasSummary = FEATURE_SUMMARY == FEATURE_STATE.ON;
    if (hasSearch && hasSummary) {
      return t('SummarizeVideo');
    } else if (hasSearch) {
      return t('CreateVideoEmbedding');
    } else {
      return t('SummarizeVideo');
    }
  };

  return (
    <>
      {FEATURE_SUMMARY == FEATURE_STATE.ON && <PromptInputModal />}

      <SummarizeModal open={showSummarizeModal} onClose={() => setShowSummarizeModal(false)} />

      {FEATURE_SEARCH == FEATURE_STATE.ON && (
        <VideoEmbeddingModal open={showEmbeddingModal} onClose={() => setShowEmbeddingModal(false)} />
      )}

      <StyledHeader data-testid='app-header'>
        <h1 id='app-page-title' className='vss-topbar__title' tabIndex={-1}>
          {pageTitle}
        </h1>
        <span className='spacer'></span>

        {/* Show main action button based on features */}
        <Button
          kind='primary'
          data-tour='create-summary-button'
          onClick={() => {
            const hasSearch = FEATURE_SEARCH == FEATURE_STATE.ON;
            const hasSummary = FEATURE_SUMMARY == FEATURE_STATE.ON;

            if (hasSearch && !hasSummary) {
              // Only search feature enabled, open embedding modal
              dispatch(LoadTags());
              setShowEmbeddingModal(true);
            } else {
              // Summary feature enabled (with or without search), open summarize modal
              dispatch(LoadTags());
              // Switch to summary view when both features are enabled
              if (hasSearch && hasSummary) {
                dispatch(UIActions.setMux(MuxFeatures.SUMMARY));
              }
              setShowSummarizeModal(true);
            }
          }}
          disabled={false}
        >
          {getVideoUploadAction()}
        </Button>
      </StyledHeader>
    </>
  );
};

export default Navbar;
