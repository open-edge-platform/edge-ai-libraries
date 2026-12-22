// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { FC, useMemo, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { ASSETS_ENDPOINT } from '../../config';
import { useAppSelector } from '../store';
import { SearchSelector } from './searchSlice';
import { resolveSearchResultVideoUrl, resolveVideoUrl } from '../video/videoUrl';
import { useSeekableVideo } from '../video/useSeekableVideo';
import { ScoreDisplay } from '../../components/Search/ScoreDisplay';
import { ObservedTimeLabel } from '../../components/Search/ObservedTimeLabel';
import { normalizeTags, ResultTags } from '../../components/Search/ResultTags';
import { videoDisplayName } from '../../components/Videos/videoLibrary';
import { liveStreamDisplayName } from '../streams/streams';
import { NewResultBadge } from '../../components/Search/SearchRefresh';
import { useInView } from '../../hooks/useInView';
import { searchResultKey } from './resultKey';
import { DetectionOverlay } from '../../components/Search/DetectionOverlay';
import { resultDetection } from '../../components/Search/detection';

export interface VideoTileProps {
  resultIndex: number; // Index in the selectedResults array
}

export const VideoTile: FC<VideoTileProps> = ({ resultIndex }) => {
  const videoRef = useRef<HTMLVideoElement>(null);
  const playerRef = useRef<HTMLDivElement>(null);
  const inView = useInView(playerRef);
  const { t } = useTranslation();

  // Get the search result directly from Redux
  const { selectedResults } = useAppSelector(SearchSelector);
  const searchResult = selectedResults[resultIndex];
  const streams = useAppSelector((state) => state.streams?.streams);

  const { metadata, video } = searchResult || {};

  const videoUrl = resolveVideoUrl(video, ASSETS_ENDPOINT) ?? resolveSearchResultVideoUrl(metadata, ASSETS_ENDPOINT);

  const seekTime = typeof metadata?.timestamp === 'number' ? metadata.timestamp : 0;
  const loadFailed = useSeekableVideo(videoRef, videoUrl, seekTime, inView);
  const unavailable = !videoUrl || loadFailed;
  const tags = useMemo(() => normalizeTags(metadata?.tags), [metadata?.tags]);
  const detection = useMemo(() => resultDetection(metadata?.best_frame_info), [metadata?.best_frame_info]);

  // Same names as the Camera / video grouping: stream name for live hits, library name for uploads.
  const streamId = searchResult?.streamId;
  const sourceName = streamId
    ? liveStreamDisplayName(
        streamId,
        streams,
        (id) => t('unknownCamera', { id }),
        metadata?.best_frame_info?.stream_name,
      )
    : video && (video.name || video.dataStore?.fileName)
      ? videoDisplayName(video)
      : (metadata?.video_id ?? '');

  // If no search result at this index, don't render
  if (!searchResult) {
    return null;
  }

  return (
    <div className='video-tile'>
      <div ref={playerRef} className='video-tile__player'>
        <NewResultBadge resultKey={searchResultKey(searchResult, resultIndex)} />
        {inView &&
          (unavailable ? (
            <div className='video-tile__placeholder'>
              {t(streamId ? 'liveClipUnavailable' : 'videoNotAvailable')}
            </div>
          ) : (
            <>
              <video ref={videoRef} controls preload='metadata'>
                <source src={videoUrl} type='video/mp4' />
              </video>
              <DetectionOverlay videoRef={videoRef} detection={detection} />
            </>
          ))}
      </div>
      <div className='relevance'>
        {sourceName && (
          <p className='result-source' title={sourceName}>
            {sourceName}
          </p>
        )}
        <ScoreDisplay relevanceScore={metadata?.relevance_score} scoreBreakdown={metadata?.score_breakdown} />
        <ObservedTimeLabel result={searchResult} />
        <ResultTags tags={tags} className='result-tags' />
      </div>
    </div>
  );
};
