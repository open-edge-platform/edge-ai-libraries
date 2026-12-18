// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { ApiProperty, ApiPropertyOptional } from '@nestjs/swagger';
import { VideoEntity } from 'src/video-upload/models/video.entity';

export type TimeFilterUnit = 'minutes' | 'hours' | 'days' | 'weeks';

export class TimeFilterSelection {
  @ApiPropertyOptional({ description: 'Relative time value', example: 7 })
  value?: number;

  @ApiPropertyOptional({
    enum: ['minutes', 'hours', 'days', 'weeks'],
    description: 'Time unit for relative filter',
  })
  unit?: TimeFilterUnit;

  @ApiPropertyOptional({
    description: 'Start date (ISO 8601)',
    example: '2025-01-01T00:00:00Z',
  })
  start?: string;

  @ApiPropertyOptional({
    description: 'End date (ISO 8601)',
    example: '2025-12-31T23:59:59Z',
  })
  end?: string;

  @ApiPropertyOptional({ description: 'Filter source identifier' })
  source?: string;
}

export class SearchQueryDTO {
  @ApiPropertyOptional({
    description:
      'Non-blank text search query. Provide exactly one of `query`, ' +
      '`image` or `imageUrl`.',
    example: 'person walking',
  })
  query?: string;

  @ApiPropertyOptional({
    description:
      'Query image as a base64 string or data URL, for image-based search. ' +
      'Provide exactly one of `query`, `image` or `imageUrl`. Only ' +
      'supported in frame-embedding modes (Search and Dual UI).',
  })
  image?: string;

  @ApiPropertyOptional({
    description:
      'Reference to a query image previously uploaded with ' +
      '`POST /search/images`: its `imageUrl`, `imagePath` or `imageId`. ' +
      'Any host is accepted; only the path is used. Provide exactly one of ' +
      '`query`, `image` or `imageUrl`. Only supported in frame-embedding ' +
      'modes (Search and Dual UI).',
    example:
      'http://192.168.1.10:12345/datastore/video-summary/search-images/3f0c1f1e-7c1b-4a8e-9a55-0d6f6c2b9e11.jpg',
  })
  imageUrl?: string;

  @ApiPropertyOptional({
    description: 'Comma-separated tags to filter by',
    example: 'outdoor,daytime',
  })
  tags?: string;

  @ApiPropertyOptional({
    type: TimeFilterSelection,
    description: 'Time range filter',
    nullable: true,
  })
  timeFilter?: TimeFilterSelection | null;

  @ApiPropertyOptional({
    description:
      'Minimum peak score (0-1). Frames whose similarity is below it are ' +
      'dropped at retrieval, so every returned segment has a best frame at ' +
      'or above it. 0 disables the filter; omit to use the deployment ' +
      'default (SEARCH_MIN_PEAK_SCORE, see GET /search/config).',
    minimum: 0,
    maximum: 1,
    example: 0.2,
  })
  minPeakScore?: number;
}

export class RefetchBodyDTO {
  @ApiPropertyOptional({
    type: TimeFilterSelection,
    description: 'Optional time filter override',
  })
  timeFilter?: TimeFilterSelection;

  @ApiPropertyOptional({
    description:
      'Optional minimum peak score override (0-1, 0 = off). Saved on the ' +
      'query and used by later refetches and watched-query refreshes.',
    minimum: 0,
    maximum: 1,
  })
  minPeakScore?: number;

  @ApiPropertyOptional({
    type: [String],
    description:
      'Optional tag filter override. Replaces the tags saved on the query; ' +
      'an empty array searches every video. Saved for later refetches.',
    example: ['outdoor', 'daytime'],
  })
  tags?: string[];
}

export class WatchBodyDTO {
  @ApiProperty({ description: 'Whether to watch this query' })
  watch: boolean;

  @ApiPropertyOptional({
    description:
      'Optional minimum peak score (0-1, 0 = off) saved on the query and ' +
      'applied at retrieval by every watched refresh. When it changes, the ' +
      'query re-runs immediately. Omit to keep the current threshold.',
    minimum: 0,
    maximum: 1,
  })
  minPeakScore?: number;
}

export enum SearchQueryStatus {
  IDLE = 'idle',
  RUNNING = 'running',
  ERROR = 'error',
}

export interface SearchShimQuery {
  query_id: string;
  query?: string;
  image_base64?: string;
  tags?: string[];
  time_filter?: { start: string; end: string };
  min_peak_score?: number;
}

export interface SearchResultRO {
  results: SearchResultBody[];
}
export interface SearchResultBody {
  query_id: string;
  results: SearchResult[];
  error?: string;
}

/**
 * Addressing + provenance for the exact peak-scoring frame of a search hit.
 *
 * Produced by search-ms and passed through unchanged. A downstream agent takes
 * these fields straight to `GET /manager/frames` to fetch the actual pixels of
 * the frame that matched (to hand to a VLM, etc.).
 */
export interface BestFrameInfo {
  /** Uploaded video_id or live stream_id — the `video_id` for GET /manager/frames. */
  video_id: string;
  /** Bucket/top-level directory holding the media. */
  bucket_name: string;
  /**
   * Seconds from the start of the addressed media to the peak frame. Pass this
   * (NOT the segment-level `seek_timestamp`) as `timestamp` to GET /manager/frames.
   */
  timestamp: number;
  /** Frame index of the peak frame within its source. */
  frame_number: number;
  /** 'full_frame' or 'detected_crop' — how the peak frame was embedded. */
  frame_type: string;
  /** Detector confidence when the peak came from a detected crop; else null. */
  detection_confidence?: number | null;
  /** Detected object label when the peak came from a detected crop; else null. */
  detected_label?: string | null;
  /** True when the peak frame is a detected-object crop rather than a full frame. */
  is_detected_crop: boolean;
  /** Index of the crop among a frame's detections; null for full frames. */
  crop_index?: number | null;
  /**
   * Pixel box [x1, y1, x2, y2] of the detected crop. Supply to GET /manager/frames
   * with variant='crop' to get just the region; omit for the full frame.
   */
  crop_bbox?: number[] | null;
  /** True for live-stream hits, whose pixels live in a per-stream segment. */
  is_live: boolean;
  /**
   * Relative object path of the segment holding a live frame, e.g.
   * 'segments/1790655530.mp4'. REQUIRED as `media_path` for live frames.
   */
  media_path?: string | null;
  /** Camera name recorded when a live frame was indexed; null for uploads. */
  stream_name?: string | null;
}

export interface SearchResult {
  id: string | null;
  metadata: {
    bucket_name: string;
    clip_duration: number;
    date: string;
    date_time: string;
    day: number;
    fps: number;
    frames_in_clip: number;
    hours: number;
    id: string;
    interval_num: number;
    minutes: number;
    month: number;
    seconds: number;
    time: string;
    timestamp: number;
    total_frames: number;
    video: string;
    video_id: string;
    video_path: string;
    video_rel_url: string;
    video_remote_path: string;
    video_url: string;
    year: number;
    relevance_score: number;
    // Present on aggregated (clip-level) results returned by the search
    // backend. These, not `id`/`interval_num`, are what actually identify
    // which moment of a video matched.
    /**
     * Point (seconds into the video) to seek playback to, as returned by
     * the search-ms frame-to-video aggregation. Only present in
     * frame-embedding search modes (Search and Dual UI); older/VDMS result
     * shapes may omit it.
     */
    seek_timestamp?: number;
    segment_start?: number;
    segment_end?: number;
    // Addressing for the exact peak-scoring frame of this hit. Pass-through
    // from search-ms; feed these fields to GET /manager/frames.
    best_frame_info?: BestFrameInfo;
  };
  video?: VideoEntity;
  /**
   * Gateway-relative, directly downloadable/playable path for this hit's
   * source video, e.g. `/my-bucket/<videoId>/source.mp4`. Prefix with the
   * datastore base URL (the same host the search request itself was sent to,
   * with `/datastore` in place of `/manager`) to get a fully qualified,
   * host-reachable link. Present whenever the hit's `video_id` matches a
   * known video with object-store info; absent otherwise (e.g. the video was
   * deleted after being indexed).
   */
  videoPlaybackUrl?: string;
  /**
   * Wall-clock time (ISO-8601, UTC) of this hit's peak frame, for sorting
   * results on a timeline. Live hits: the segment's recording start plus the
   * frame offset (true capture time). Uploaded videos: the time the video was
   * uploaded to VSS plus the frame offset, since uploads carry no reliable
   * capture time. Absent when neither can be determined.
   */
  observedAt?: string;
  /** What `observedAt` is based on: `live` capture time or `upload` time. */
  timeSource?: ObservedTimeSource;
  /** Live stream (camera) id for live hits; absent for uploaded videos. */
  streamId?: string;
  page_content: string;
  type: string;
}

export type ObservedTimeSource = 'live' | 'upload';

export interface SearchQuery {
  dbId?: number;
  queryId: string;
  query: string;
  image?: string | null;
  watch: boolean;
  results: SearchResult[];
  queryStatus: SearchQueryStatus;
  tags: string[];
  timeFilter?: TimeFilterSelection | null;
  /** Minimum peak score the query searches with (0 = no filtering). */
  minPeakScore?: number | null;
  createdAt: string;
  updatedAt: string;
  errorMessage?: string;
  lastRefreshedAt?: string | null;
  resultsFingerprint?: string | null;
}

/** Socket payload for a watched-query refresh that found no changes. */
export interface SearchRefreshedPayload {
  queryId: string;
  lastRefreshedAt: string;
}
