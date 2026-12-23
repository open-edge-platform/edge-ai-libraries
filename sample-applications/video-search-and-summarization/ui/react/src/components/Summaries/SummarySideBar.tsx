// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { FC, useEffect } from 'react';
import { IconButton } from '@carbon/react';
import styled from 'styled-components';
import { useTranslation } from 'react-i18next';
import { shallowEqual } from 'react-redux';
import { useAppDispatch, useAppSelector } from '../../redux/store.ts';
import { selectCaptioningStateIds } from '../../redux/summary/videoFrameSlice.ts';
import { isSummaryFailed, isSummaryRunning } from '../Videos/videoLibrary.ts';
import { SummaryLoad, SummarySelector } from '../../redux/summary/summarySlice.ts';
import { openSummary } from '../../redux/navigation.ts';
import SummarySideBarItem from './SummarySideBarItem.tsx';

// Lives in the app sidebar's recents area; shrinks and scrolls when it shares it with searches.
const SidebarContainer = styled.section`
  display: flex;
  flex-direction: column;
  flex: 0 1 auto;
  min-height: 0;
`;

export const Navigation = styled.div`
  padding: 0.75rem 0.75rem 0.375rem 1.125rem;
  font-size: 0.6875rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--oep-muted-foreground);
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

export interface SummarySidebarProps {
  /** Highlights the selected summary only while the Summaries page is showing. */
  active?: boolean;
}

export const SummarySidebar: FC<SummarySidebarProps> = ({ active = true }) => {
  const { sidebarSummaries } = useAppSelector(SummarySelector);
  const captioningStateIds = useAppSelector(selectCaptioningStateIds, shallowEqual);

  const { t } = useTranslation();

  const dispatch = useAppDispatch();

  useEffect(() => {
    dispatch(SummaryLoad());
  }, []);

  const sidebarList = sidebarSummaries.map((curr) => {
    const running = isSummaryRunning(curr, captioningStateIds.includes(curr.stateId));
    return (
      <SummarySideBarItem
        item={{
          ...curr,
          selected: active && curr.selected,
          running,
          failed: !running && isSummaryFailed(curr),
        }}
        key={curr.stateId}
        onClick={() => {
          dispatch(openSummary(curr.stateId));
        }}
      />
    );
  });

  return (
    <>
      <SidebarContainer data-tour='previous-summaries' aria-labelledby='recent-summaries-heading'>
        <Navigation id='recent-summaries-heading'>{t('Summaries')}</Navigation>
        <ScrollableContainer>{sidebarList}</ScrollableContainer>
      </SidebarContainer>
    </>
  );
};

export default SummarySidebar;
