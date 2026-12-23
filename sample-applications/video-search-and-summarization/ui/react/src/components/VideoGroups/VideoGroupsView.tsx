// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { FC, useContext, useMemo, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import styled from 'styled-components';
import { InlineLoading } from '@carbon/react';
import { useAppSelector } from '../../redux/store';
import { ResultGroupBy, ScoreBreakdown, SearchResult } from '../../redux/search/search';
import { videosSelector } from '../../redux/video/videoSlice';
import { SearchSelector } from '../../redux/search/searchSlice';
import { ASSETS_ENDPOINT } from '../../config';
import { resolveSearchResultVideoUrl, resolveVideoUrl } from '../../redux/video/videoUrl';
import { useSeekableVideo } from '../../redux/video/useSeekableVideo';
import { ScoreDisplay } from '../Search/ScoreDisplay';
import { ObservedTimeLabel } from '../Search/ObservedTimeLabel';
import { normalizeTags, ResultTags, TagPaletteContext } from '../Search/ResultTags';
import { TAG_PALETTE, tagPaletteEntry, UNTAGGED_COLORS } from '../../utils/tagPalette';
import { resultSource } from '../../redux/search/resultOrder';
import { videoDisplayName } from '../Videos/videoLibrary';
import { liveStreamDisplayName } from '../../redux/streams/streams';
import { searchResultKey } from '../../redux/search/resultKey';
import { NewResultBadge } from '../Search/SearchRefresh';
import { DetectionOverlay } from '../Search/DetectionOverlay';
import { resultDetection } from '../Search/detection';

const VideoGroupsContainer = styled.div`
  padding: 1rem;
  width: 100%;
  /* No internal height cap/scroll: the grouped view flows to its natural height
     so the content panel (QueryContentWrapper) owns the single scrollbar, matching
     the ungrouped tile view. This keeps telemetry able to extend the page. */
  background-color: var(--color-gray-0);
`;

const GroupHeader = styled.h2`
  margin-bottom: 1rem;
  color: var(--color-dark-7);
  font-size: 1.5rem;
  font-weight: 600;
`;

const TagGroup = styled.div<{ $backgroundColor: string }>`
  margin-bottom: 2rem;
  padding: 1.5rem;
  border-radius: var(--oep-radius);
  background-color: ${({ $backgroundColor }) =>
    `color-mix(in srgb, ${$backgroundColor} var(--oep-palette-strength), var(--oep-background))`};
  border: 2px solid
    ${({ $backgroundColor }) =>
      `color-mix(in srgb, ${$backgroundColor} var(--oep-palette-strength), var(--oep-background))`};
  box-shadow: var(--oep-shadow-sm);
`;

const TagHeader = styled.h3`
  margin-bottom: 1rem;
  color: var(--color-dark-7);
  font-size: 1.2rem;
  font-weight: 600;
  display: flex;
  align-items: center;
  gap: 0.5rem;
`;

const TagBadge = styled.span`
  background-color: color-mix(in srgb, var(--oep-background) 80%, transparent);
  padding: 0.25rem 0.75rem;
  border-radius: var(--oep-radius);
  font-size: 0.875rem;
  font-weight: 500;
`;

const VideoGrid = styled.div`
  display: grid;
  /* Fixed-width columns (not minmax(..., 1fr)): tiles must keep a stable size
     and left-align instead of stretching to fill the row when only a couple of
     results remain (e.g. after a date filter narrows the set). */
  /* Same tile width as the ungrouped results grid. */
  grid-template-columns: repeat(auto-fill, 18.5rem);
  justify-content: start;
  gap: 1rem;
`;

const VideoCard = styled.div`
  position: relative;
  background: color-mix(in srgb, var(--oep-background) 90%, transparent);
  border-radius: var(--oep-radius);
  padding: 1rem;
  box-shadow: var(--oep-shadow-sm);
  border: 1px solid color-mix(in srgb, var(--oep-background) 30%, transparent);
  transition:
    transform 0.2s ease,
    box-shadow 0.2s ease;

  &:hover {
    transform: translateY(-2px);
    box-shadow: var(--oep-shadow-md);
  }
`;

const VideoPlayer = styled.video`
  width: 100%;
  height: 12.5rem;
  object-fit: cover;
  border-radius: var(--oep-radius-sm);
  margin-bottom: 0.5rem;
  background-color: var(--color-gray-2);
`;

const VideoPlaceholder = styled.div`
  width: 100%;
  height: 12.5rem;
  background-color: var(--color-gray-2);
  border-radius: var(--oep-radius-sm);
  margin-bottom: 0.5rem;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--oep-foreground);
  font-size: 0.875rem;
  padding: 1rem;
  text-align: center;
`;

const TimestampBadge = styled.span`
  background-color: var(--color-dark-7, #343a3f);
  color: var(--oep-inverse-foreground);
  padding: 0.125rem 0.5rem;
  border-radius: var(--oep-radius-sm);
  font-size: 0.75rem;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
`;

const RelevanceScore = styled.div`
  color: var(--color-text-primary);
  padding: 0.25rem 0.5rem;
  margin-right: 0.5rem;
  font-size: 0.85rem;
  font-weight: 600;
`;

const VideoCardWrapper = styled.div`
  position: relative;
`;

const BottomInfo = styled.div`
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.25rem;
  margin-top: 0.5rem;
`;

const EmptyState = styled.div`
  text-align: center;
  padding: 3rem;
  color: var(--color-gray-7);
`;

/**
 * A single search hit (one clip of one video at one timestamp).
 *
 * Grouping is done per search result rather than per video: a query can return
 * many hits from the same video at different timestamps, and every one of them
 * must stay visible, exactly as in the ungrouped result list.
 */
interface SearchClip {
  /** Stable identity of the search hit, unique even within one video. */
  key: string;
  videoId: string;
  name: string;
  url: string;
  tags: string[];
  timestamp: number;
  relevanceScore: number;
  scoreBreakdown?: ScoreBreakdown;
  /** Camera/video identity used by "group by camera". */
  sourceKey: string;
  isLive: boolean;
  result: SearchResult;
}

interface ClipGroup {
  key: string;
  title: string;
  clips: SearchClip[];
  videoCount: number;
  color: string;
  /** Set for camera/video groups: whether the source is a live stream. */
  isLive?: boolean;
}

const formatTimestamp = (seconds: number): string => {
  if (!Number.isFinite(seconds) || seconds < 0) return '00:00';
  const total = Math.floor(seconds);
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
};

/**
 * Search metadata as consumed here. `SearchResult['metadata']` is typed against
 * the interval-based index, but the frame/crop index adds and omits fields, so
 * everything this view reads is treated as optional.
 */
type ClipMetadata = Partial<SearchResult['metadata']> & {
  title?: string;
  name?: string;
};

interface ClipCardProps {
  clip: SearchClip;
  resolvedUrl: string;
}

/**
 * Renders one search hit and seeks the player to the hit's timestamp.
 *
 * The seek has to be driven by `loadedmetadata` because `load()` resets
 * `currentTime` and duration is unknown until the container is parsed. This
 * mirrors the ungrouped `VideoTile` behavior.
 */
const ClipCard: FC<ClipCardProps> = ({ clip, resolvedUrl }) => {
  const videoRef = useRef<HTMLVideoElement>(null);
  const { t } = useTranslation();

  const loadFailed = useSeekableVideo(videoRef, resolvedUrl, clip.timestamp);
  const unavailable = !resolvedUrl || loadFailed;
  const bestFrame = clip.result.metadata?.best_frame_info;
  const detection = useMemo(() => resultDetection(bestFrame), [bestFrame]);

  return (
    <VideoCard>
      <VideoCardWrapper>
        <NewResultBadge resultKey={searchResultKey(clip.result, 0)} />
        {unavailable ? (
          <VideoPlaceholder>{t(clip.isLive ? 'liveClipUnavailable' : 'videoNotAvailable')}</VideoPlaceholder>
        ) : (
          <>
            <VideoPlayer ref={videoRef} controls preload='metadata'>
              <source src={resolvedUrl} type='video/mp4' />
            </VideoPlayer>
            <DetectionOverlay videoRef={videoRef} detection={detection} />
          </>
        )}
      </VideoCardWrapper>

      <BottomInfo>
        <RelevanceScore>
          <ScoreDisplay relevanceScore={clip.relevanceScore} scoreBreakdown={clip.scoreBreakdown} />
        </RelevanceScore>
        <TimestampBadge>{formatTimestamp(clip.timestamp)}</TimestampBadge>
        <ObservedTimeLabel result={clip.result} />
        <ResultTags tags={clip.tags} />
      </BottomInfo>
    </VideoCard>
  );
};

export interface VideoGroupsViewProps {
  groupBy?: Exclude<ResultGroupBy, 'none'>;
}

export const VideoGroupsView: FC<VideoGroupsViewProps> = ({ groupBy = 'tag' }) => {
  const { t } = useTranslation();
  const { getVideoUrl } = useAppSelector(videosSelector);
  const { selectedQuery, selectedResults, isSelectedInitialLoading } = useAppSelector(SearchSelector);
  const tagPaletteIndex = useContext(TagPaletteContext);
  // Camera names are a nicety; the streams slice may not be loaded (or present).
  const streams = useAppSelector((state) => state.streams?.streams);
  const sortBy = selectedQuery?.sortBy ?? 'relevance';

  // One clip per search result, so hits from the same video at different
  // timestamps are all preserved.
  const searchClips: SearchClip[] = useMemo(() => {
    if (!selectedResults || selectedResults.length === 0) return [];

    // Stable, position-independent keys so refreshing a watched query does not remount
    // clips that are still in the result set. Identical video/timestamp pairs are rare
    // but get a suffix so React keys stay unique.
    const seen = new Map<string, number>();

    return selectedResults
      .map((result: SearchResult) => {
        const meta: ClipMetadata = result.metadata ?? {};
        const videoId = meta.video_id || meta.id;
        const source = resultSource(result);
        if (!videoId || !source) return null;

        const timestamp = typeof meta.timestamp === 'number' ? meta.timestamp : 0;
        const baseKey = `${videoId}-${timestamp}`;
        const occurrence = seen.get(baseKey) ?? 0;
        seen.set(baseKey, occurrence + 1);

        return {
          key: occurrence === 0 ? baseKey : `${baseKey}-${occurrence}`,
          videoId,
          name: result.video ? videoDisplayName(result.video) : (meta.name ?? meta.title ?? videoId),
          // Fall back to the object store directly. The dataprep download URLs in
          // metadata are not browser-addressable and do not support ranges.
          url:
            resolveVideoUrl(result.video, ASSETS_ENDPOINT) || resolveSearchResultVideoUrl(meta, ASSETS_ENDPOINT) || '',
          tags: normalizeTags(meta.tags),
          timestamp,
          relevanceScore: typeof meta.relevance_score === 'number' ? meta.relevance_score : 0,
          scoreBreakdown: meta.score_breakdown as ScoreBreakdown | undefined,
          sourceKey: source.key,
          isLive: source.isLive,
          result,
        } as SearchClip;
      })
      .filter((clip: SearchClip | null): clip is SearchClip => clip !== null);
  }, [selectedResults]);

  // Groups appear in order of their first clip and clips keep the selected
  // sort, so a time sort puts the most recently active group first (like
  // ORDER BY time ... GROUP BY source).
  const clipGroups: ClipGroup[] = useMemo(() => {
    const groups = new Map<string, { title: string; isLive?: boolean; clips: SearchClip[] }>();

    const addToGroup = (key: string, title: string, clip: SearchClip, isLive?: boolean) => {
      if (!groups.has(key)) groups.set(key, { title, isLive, clips: [] });
      groups.get(key)!.clips.push(clip);
    };

    searchClips.forEach((clip) => {
      if (groupBy === 'camera') {
        const streamId = clip.result.streamId;
        const title = clip.isLive
          ? streamId
            ? liveStreamDisplayName(
                streamId,
                streams,
                (id) => t('unknownCamera', { id }),
                clip.result.metadata?.best_frame_info?.stream_name,
              )
            : clip.videoId
          : clip.name;
        addToGroup(clip.sourceKey, title, clip, clip.isLive);
      } else if (clip.tags.length === 0) {
        addToGroup('Untagged', 'Untagged', clip);
      } else {
        clip.tags.forEach((tag) => addToGroup(tag, tag, clip));
      }
    });

    // Tag groups take the same palette slot as their tag chips; camera groups
    // are numbered in display order.
    const groupColor = (key: string, i: number): string => {
      if (groupBy === 'camera') return TAG_PALETTE[i % TAG_PALETTE.length].light;
      if (key === 'Untagged') return UNTAGGED_COLORS.light;
      return tagPaletteEntry(key, tagPaletteIndex).light;
    };

    return Array.from(groups.entries()).map(([key, group], i) => ({
      key,
      title: group.title,
      isLive: group.isLive,
      clips:
        sortBy === 'relevance' ? [...group.clips].sort((a, b) => b.relevanceScore - a.relevanceScore) : group.clips,
      videoCount: new Set(group.clips.map((clip) => clip.videoId)).size,
      color: groupColor(key, i),
    }));
  }, [searchClips, groupBy, sortBy, streams, t, tagPaletteIndex]);

  const heading =
    groupBy === 'camera' ? t('groupsByCamera', 'Results by Camera / Video') : t('VideoGroups', 'Video Groups by Tags');

  // First run of the query: show placeholders rather than a misleading "no results" state.
  // A refresh keeps its existing groups mounted and relies on the results header indicator instead.
  if (isSelectedInitialLoading) {
    return (
      <VideoGroupsContainer data-testid='video-groups-skeleton'>
        <GroupHeader>{heading}</GroupHeader>
        <EmptyState>
          <InlineLoading status='active' description={t('searchRunning')} />
        </EmptyState>
      </VideoGroupsContainer>
    );
  }

  // If no search results, show a helpful empty state
  if (!selectedResults || selectedResults.length === 0) {
    return (
      <VideoGroupsContainer>
        <GroupHeader>{heading}</GroupHeader>
        <EmptyState>
          <h3>{t('NoSearchResults', 'No Search Results')}</h3>
          <p>{t('NoSearchResultsDescription', 'Please run a search to see grouped results by tag.')}</p>
        </EmptyState>
      </VideoGroupsContainer>
    );
  }

  if (clipGroups.length === 0) {
    return (
      <VideoGroupsContainer>
        <GroupHeader>{heading}</GroupHeader>
        <EmptyState>
          <h3>{t('NoTaggedVideos', 'No Tagged Videos')}</h3>
          <p>{t('NoTaggedVideosDescription', 'The search returned results but none have tags to group by.')}</p>
        </EmptyState>
      </VideoGroupsContainer>
    );
  }

  return (
    <VideoGroupsContainer>
      <GroupHeader>{heading}</GroupHeader>

      {clipGroups.map((group) => (
        <TagGroup key={group.key} $backgroundColor={group.color} data-testid='result-group'>
          <TagHeader>
            {group.title}
            {group.isLive === undefined ? (
              <TagBadge>{t('groupVideoCount', { count: group.videoCount })}</TagBadge>
            ) : (
              <TagBadge>{group.isLive ? t('groupLive', 'Live') : t('groupUploaded', 'Video')}</TagBadge>
            )}
            <TagBadge>{t('groupResultCount', { count: group.clips.length })}</TagBadge>
          </TagHeader>

          <VideoGrid>
            {group.clips.map((clip) => {
              const reduxVideoUrl = getVideoUrl ? getVideoUrl(clip.videoId) : null;
              return <ClipCard key={`${group.key}-${clip.key}`} clip={clip} resolvedUrl={reduxVideoUrl || clip.url} />;
            })}
          </VideoGrid>
        </TagGroup>
      ))}
    </VideoGroupsContainer>
  );
};

export default VideoGroupsView;
