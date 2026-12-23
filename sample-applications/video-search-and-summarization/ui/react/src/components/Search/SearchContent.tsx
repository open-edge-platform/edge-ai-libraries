// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { FC, useMemo } from 'react';
import styled from 'styled-components';
import { useAppSelector } from '../../redux/store';
import { useTranslation } from 'react-i18next';
import { SkeletonPlaceholder, SkeletonText } from '@carbon/react';
import { SearchSelector } from '../../redux/search/searchSlice';
import { StateActionStatus } from '../../redux/summary/summary';
import { VideoTile } from '../../redux/search/VideoTile';
import VideoGroupsView from '../VideoGroups/VideoGroupsView';
import { imageSearchEnabled } from '../../utils/featureFlags';
import MapDrawer from '../MapView/MapDrawer';
import { SearchHome, SearchResultsDock, SearchResultsHeader } from './SearchEntry';
// Keying by clip identity rather than array position keeps unchanged tiles mounted when a
// watched query refreshes, so their <video> elements are not torn down and reloaded.
import { searchResultKey } from '../../redux/search/resultKey';
import { buildTagPaletteIndex } from '../../utils/tagPalette';
import { normalizeTags, TagPaletteContext } from './ResultTags';

// Column: search bar and filters pinned on top at full width, results row below.
const SearchContentLayout = styled.div`
  display: flex;
  flex-flow: column nowrap;
  width: 100%;
  height: 100%;
  min-height: 0;
  overflow: hidden;
`;

// Row so the Map View drawer sits beside the results and squeezes only them
// instead of overlapping.
const ResultsRow = styled.div`
  display: flex;
  flex-flow: row nowrap;
  flex: 1 1 0%;
  width: 100%;
  min-height: 0;
  overflow: hidden;
`;

const QueryContentWrapper = styled.div`
  display: flex;
  flex-flow: column nowrap;
  align-items: flex-start;
  justify-content: flex-start;
  flex: 1 1 auto;
  min-width: 0;
  /* The results panel owns the results scrollbar: tiles + telemetry flow
     naturally and this wrapper scrolls as one unit. min-height:0 lets it shrink
     to the results row so overflow actually scrolls instead of pushing the
     layout past the viewport. */
  height: 100%;
  min-height: 0;
  overflow-x: hidden;
  overflow-y: auto;
  /* Dim the results being replaced; the header keeps full contrast. */
  > :not(.vss-results-head) {
    transition: opacity 0.15s ease;
  }
  &.is-refreshing > :not(.vss-results-head) {
    opacity: 0.55;
  }
  @media (prefers-reduced-motion: reduce) {
    > :not(.vss-results-head) {
      transition: none;
    }
  }
  .videos-container {
    display: grid;
    /* Fixed-width columns so tiles keep a stable size and left-align instead of
       stretching to fill the row when only a couple of results remain.
       width:100% is required: this sits in an align-items:flex-start column
       flex, so without a definite width the grid's auto-fill collapses to a
       single column and tiles stack vertically. No internal overflow here: the
       container grows to its natural height so tiles never shrink and lose their
       playback controls; scrolling is handled by the panel above. */
    width: 100%;
    /* With the 80% root font size this gives four tiles at 1280px, five at
       1536px and six at 1920px, while the score row still fits on one line. */
    grid-template-columns: repeat(auto-fill, 18.5rem);
    justify-content: start;
    gap: 1rem;
    padding: 1rem;
    .video-tile {
      position: relative;
      width: 100%;
      border: 1px solid rgba(0, 0, 0, 0.2);
      border-radius: var(--oep-radius);
      overflow: hidden;
      .video-tile__player {
        position: relative;
        aspect-ratio: 16 / 9;
        background: var(--oep-video-background);
      }
      .video-tile__placeholder {
        display: grid;
        place-items: center;
        height: 100%;
        padding: 1rem;
        background: var(--oep-background);
        color: var(--oep-foreground);
        text-align: center;
        font-size: 0.875rem;
      }
      video {
        display: block;
        width: 100%;
        height: 100%;
        object-fit: contain;
      }
      .relevance {
        padding: 1rem;
      }
      .result-source {
        font-weight: 600;
        margin-bottom: 0.25rem;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
      }
      .result-tags {
        margin-top: 0.5rem;
      }
    }
  }
`;

export const statusClassName = {
  [StateActionStatus.NA]: 'gray',
  [StateActionStatus.READY]: 'purple',
  [StateActionStatus.IN_PROGRESS]: 'blue',
  [StateActionStatus.COMPLETE]: 'green',
  [StateActionStatus.QUEUED]: 'cool-gray',
  [StateActionStatus.ERROR]: 'red',
};

export const statusClassLabel = {
  [StateActionStatus.NA]: 'naTag',
  [StateActionStatus.READY]: 'readyTag',
  [StateActionStatus.IN_PROGRESS]: 'progressTag',
  [StateActionStatus.COMPLETE]: 'completeTag',
  [StateActionStatus.QUEUED]: 'queuedTag',
  [StateActionStatus.ERROR]: 'errorWithUpperCase',
};

const ErrorMessageWrapper = styled.div`
  padding: 1.5rem;
  background-color: var(--oep-error-tint);
  border: 1px solid var(--oep-error);
  border-radius: var(--oep-radius);
  margin: 1rem;
  display: flex;
  align-items: flex-start;
  gap: 1rem;

  .error-icon {
    font-size: 1.5rem;
    flex-shrink: 0;
  }

  .error-content {
    flex: 1;
    display: flex;
    flex-direction: column;
    gap: 0.75rem;
  }

  .error-title {
    font-weight: 600;
    color: var(--oep-error);
    font-size: 1.1rem;
  }

  .error-text {
    color: var(--oep-muted-foreground);
    line-height: 1.4;
  }

  .error-actions {
    display: flex;
    gap: 0.5rem;
    margin-top: 0.5rem;
  }
`;

// Sized through CSS rather than an inline `style` prop, since older @carbon/react
// typings do not declare `style` on SkeletonPlaceholder.
const SkeletonTile = styled.div`
  width: 100%;

  .cds--skeleton__placeholder {
    width: 100%;
    height: 10rem;
  }
`;

const SearchResultsSkeleton: FC<{ count?: number }> = ({ count = 4 }) => (
  <div className='videos-container' data-testid='search-results-skeleton'>
    {Array.from({ length: count }, (_, index) => (
      <div className='video-tile' key={`skeleton-${index}`}>
        <SkeletonTile>
          <SkeletonPlaceholder />
        </SkeletonTile>
        <div className='relevance'>
          <SkeletonText width='60%' />
        </div>
      </div>
    ))}
  </div>
);

const VideosContainer: FC = () => {
  const { selectedQuery, selectedResults, isSelectedInitialLoading, isSelectedHasError } =
    useAppSelector(SearchSelector);
  const { t } = useTranslation();

  if (!selectedQuery) return null;

  if (isSelectedHasError) return null;

  // First run has nothing worth preserving, so show placeholders instead of a blank pane.
  // A refresh of a query that already has results deliberately falls through and keeps
  // the existing tiles mounted - see the results header "updating" indicator.
  if (isSelectedInitialLoading) return <SearchResultsSkeleton />;

  if (selectedResults.length === 0) {
    return (
      <div style={{ padding: '2rem', textAlign: 'center', color: 'var(--oep-muted-foreground)', fontStyle: 'italic' }}>
        <p>{t('noSearchResults', 'No videos found matching your search.')}</p>
        <p>
          {imageSearchEnabled
            ? t('tryDifferentSearch', 'Try a different keyword or image, or check if videos have been uploaded.')
            : t('tryDifferentSearchTextOnly', 'Try using different keywords or check if videos have been uploaded.')}
        </p>
      </div>
    );
  }

  // Identical video/timestamp pairs (e.g. overlapping live-stream segments) would
  // otherwise collide on the same React key. Duplicate keys break reconciliation and
  // leak orphaned tiles on every result-set change (switching query tabs), inflating
  // the visible count past the configured output limit. Suffix repeats so keys stay
  // unique while unchanged tiles still keep their <video> elements mounted.
  const seen = new Map<string, number>();

  return (
    <div className='videos-container'>
      {selectedResults.map((result, index) => {
        const baseKey = searchResultKey(result, index);
        const occurrence = seen.get(baseKey) ?? 0;
        seen.set(baseKey, occurrence + 1);
        const key = occurrence === 0 ? baseKey : `${baseKey}-${occurrence}`;
        return <VideoTile key={key} resultIndex={index} />;
      })}
    </div>
  );
};

const ErrorMessage: FC = () => {
  const { selectedQuery } = useAppSelector(SearchSelector);
  const { t } = useTranslation();
  if (!selectedQuery?.errorMessage) return null;

  return (
    <ErrorMessageWrapper>
      <div className='error-icon'>⚠️</div>
      <div className='error-content'>
        <div className='error-title'>{t('searchErrorTitle', 'Search Failed')}</div>
        <div className='error-text'>{selectedQuery.errorMessage}</div>
      </div>
    </ErrorMessageWrapper>
  );
};

export const SearchContent: FC = () => {
  const selectedQuery = useAppSelector((state) => SearchSelector(state).selectedQuery);
  const isSelectedHasError = useAppSelector((state) => SearchSelector(state).isSelectedHasError);
  const isSelectedRefreshing = useAppSelector((state) => SearchSelector(state).isSelectedRefreshing);
  const selectedResults = useAppSelector((state) => SearchSelector(state).selectedResults);
  // One colour per tag across tiles and tag groups of this result set.
  const tagPaletteIndex = useMemo(
    () => buildTagPaletteIndex(selectedResults.flatMap((result) => normalizeTags(result.metadata?.tags))),
    [selectedResults],
  );

  if (!selectedQuery) {
    return (
      <SearchContentLayout>
        <SearchHome />
      </SearchContentLayout>
    );
  }

  // Per-query grouping: read the selected query's own setting so grouping never
  // leaks across search result pages.
  const groupBy = selectedQuery.groupBy ?? 'none';

  return (
    <SearchContentLayout>
      {/* Keyed so the bar picks up the newly opened search's text. */}
      <SearchResultsDock key={selectedQuery.queryId} query={selectedQuery} />
      <ResultsRow>
        <QueryContentWrapper
          aria-busy={isSelectedRefreshing}
          className={isSelectedRefreshing ? 'is-refreshing' : undefined}
        >
          <SearchResultsHeader />
          <TagPaletteContext.Provider value={tagPaletteIndex}>
            {groupBy !== 'none' ? (
              <VideoGroupsView groupBy={groupBy} />
            ) : isSelectedHasError ? (
              <ErrorMessage />
            ) : (
              <VideosContainer />
            )}
          </TagPaletteContext.Provider>
        </QueryContentWrapper>
        <MapDrawer />
      </ResultsRow>
    </SearchContentLayout>
  );
};

export default SearchContent;
