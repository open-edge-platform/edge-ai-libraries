// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { useState, useEffect, type FC } from 'react';
import styled from 'styled-components';
import { useTranslation } from 'react-i18next';

import Notice from '../Notice/Notice.tsx';
import Navbar from '../Navbar/Navbar.tsx';
import AppSidebar from '../AppSidebar/AppSidebar.tsx';
import Summary from '../Summaries/Summary.tsx';
import SearchMainContainer from '../Search/SearchContainer.tsx';
import OnboardingTour from '../Tour/OnboardingTour.tsx';
import VideosPage from '../Videos/VideosPage.tsx';
import SettingsPage from '../Settings/SettingsPage.tsx';
import { loadSettings } from '../../redux/settings/settingsSlice.ts';
import RightRail from '../RightRail/RightRail.tsx';
import { useAppDispatch, useAppSelector } from '../../redux/store.ts';
import { UIActions, uiSelector } from '../../redux/ui/ui.slice.ts';
import { AppView, MuxFeatures } from '../../redux/ui/ui.model.ts';
import { SummarySelector } from '../../redux/summary/summarySlice.ts';
import { SearchSelector } from '../../redux/search/searchSlice.ts';
import { FEATURE_SEARCH, FEATURE_SUMMARY } from '../../config.ts';
import { FEATURE_STATE } from '../../utils/constant.ts';
import { useHashRoute } from '../../hooks/useHashRoute.ts';
import { usePanelShortcuts } from '../../hooks/usePanelShortcuts.ts';

const StyledMain = styled.main`
  height: 100vh;
  width: 100vw;
  min-width: 60rem;
  overflow: auto;
  display: flex;
  flex-flow: row nowrap;
`;

/** Top bar over the page; the sidebar and right rail run full height beside it. */
const StyledColumn = styled.div`
  display: flex;
  flex-flow: column nowrap;
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
`;

/** Each page owns its own scrolling. */
const StyledPage = styled.div`
  display: flex;
  flex-flow: column nowrap;
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
`;

const HiddenButton = styled.button`
  display: none;
`;

const MainPage: FC = () => {
  const { t } = useTranslation();
  const message = <div>{t('noticeMessage')}</div>;
  const [isNoticeVisible, setIsNoticeVisible] = useState<boolean>(false);
  const [showTour, setShowTour] = useState<boolean>(false);
  const [dataLoaded, setDataLoaded] = useState<boolean>(false);

  const dispatch = useAppDispatch();
  const { selectedMux, view, sidebarCollapsed } = useAppSelector(uiSelector);
  const { sidebarSummaries } = useAppSelector(SummarySelector);
  const { queries } = useAppSelector(SearchSelector);

  useHashRoute();
  usePanelShortcuts();

  // The tour points at the recents lists, which a collapsed sidebar hides.
  // Saved defaults seed the search result count and the New summary dialog.
  useEffect(() => {
    void dispatch(loadSettings());
  }, [dispatch]);

  useEffect(() => {
    if (showTour && sidebarCollapsed) dispatch(UIActions.toggleSidebar());
  }, [showTour, sidebarCollapsed, dispatch]);

  useEffect(() => {
    // Mark data as loaded after initial render to prevent premature tour display
    const timer = setTimeout(() => {
      setDataLoaded(true);
    }, 100);

    return () => clearTimeout(timer);
  }, []);

  useEffect(() => {
    // Only check for tour after data has been loaded
    if (!dataLoaded) return;

    // Check if user has completed the tour
    const tourCompleted = localStorage.getItem('onboarding-tour-completed');

    // Show tour only if not completed AND no existing data
    if (!tourCompleted) {
      const hasSummaries = sidebarSummaries.length > 0;
      const hasSearches = queries.length > 0;

      // Only show tour if there's truly no data
      if (!hasSummaries && !hasSearches) {
        // Delay showing tour to ensure DOM elements are rendered
        setTimeout(() => setShowTour(true), 500);
      }
    }
  }, [dataLoaded, sidebarSummaries, queries]);

  const handleTourComplete = () => {
    setShowTour(false);
    localStorage.setItem('onboarding-tour-completed', 'true');
  };

  const getTourSteps = () => {
    const hasSearchFeature = FEATURE_SEARCH === FEATURE_STATE.ON;
    const hasBothFeatures = FEATURE_SEARCH === FEATURE_STATE.ON && FEATURE_SUMMARY === FEATURE_STATE.ON;

    // Common Step 3: Search Videos (reused in both modes)
    const searchVideosStep = {
      target: '[data-tour="search-nav"]',
      title: 'Step 3: Search Videos',
      content:
        'Open Search to describe a moment in words or with an image. Filters under the search bar narrow results by date added, tags and match strength.',
      placement: 'right' as const,
    };

    if (selectedMux === MuxFeatures.SUMMARY) {
      const steps = [
        {
          target: '[data-tour="create-summary-button"]',
          title: 'Step 1: Create New Summary',
          content:
            'Click this button to upload a video and create a new summary. You can customize parameters like summary title, tags, duration for a chunk, sample frames per chunk, and advanced settings. Review your parameters before creating the summary.',
          placement: 'bottom' as const,
        },
        {
          target: '[data-tour="previous-summaries"]',
          title: 'Step 2: Previous Summaries',
          content:
            'All your video summaries will appear here. Click on any summary to view its details, chunks, and generated summary.',
          placement: 'right' as const,
        },
      ];

      // Add Step 3 for Search Videos button when both features are enabled
      if (hasBothFeatures) {
        steps.push(searchVideosStep);
      }

      return steps;
    } else {
      const steps = [
        {
          target: '[data-tour="create-summary-button"]',
          title: 'Step 1: Create New Video Embedding',
          content:
            'Click this button to upload a video and create embeddings for search. You can customize tags or choose from available tag options. Review your parameters before creating the embedding.',
          placement: 'bottom' as const,
        },
        {
          target: '[data-tour="previous-searches"]',
          title: 'Step 2: Previous Search Queries',
          content:
            'All your search queries will appear here. Click on any query to view the search results and matching video segments.',
          placement: 'right' as const,
        },
      ];

      // Add Step 3 for Search Videos button when search feature is enabled
      if (hasSearchFeature) {
        steps.push(searchVideosStep);
      }

      return steps;
    }
  };

  const renderPage = () => {
    if (view === AppView.VIDEOS) return <VideosPage />;
    if (view === AppView.SETTINGS) return <SettingsPage />;
    if (selectedMux === MuxFeatures.SEARCH && FEATURE_SEARCH === FEATURE_STATE.ON) return <SearchMainContainer />;
    return <Summary />;
  };

  return (
    <StyledMain>
      <OnboardingTour steps={getTourSteps()} onComplete={handleTourComplete} isActive={showTour} />

      <AppSidebar />
      <StyledColumn>
        <Navbar />
        <HiddenButton data-testid='toggle-notice' onClick={() => setIsNoticeVisible(true)}>
          t('showNoticeHiddenButton')
        </HiddenButton>
        <Notice message={message} isNoticeVisible={isNoticeVisible} setIsNoticeVisible={setIsNoticeVisible} />
        <StyledPage data-testid='app-page'>{renderPage()}</StyledPage>
      </StyledColumn>
      <RightRail />
    </StyledMain>
  );
};

export default MainPage;
