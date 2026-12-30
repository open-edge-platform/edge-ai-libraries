// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { StateActionStatus } from '../summary/summary';

/** Mirrors `LiveStreamStateEnum` in multimodal-dataprep. */
export enum LiveStreamState {
  PENDING = 'pending',
  STARTING = 'starting',
  RUNNING = 'running',
  PAUSED = 'paused',
  RECONNECTING = 'reconnecting',
  ERROR = 'error',
  STOPPED = 'stopped',
}

export interface LiveStreamStats {
  frames_processed: number;
  embeddings_created: number;
  embeddings_retained?: number | null;
  segments_stored: number;
  frames_stored: number;
  reconnect_count: number;
  last_frame_ts?: number | null;
  started_ts?: number | null;
  uptime_seconds?: number | null;
}

export interface LiveStream {
  stream_id: string;
  /** Always redacted by the backend - never carries credentials. */
  stream_url: string;
  stream_name: string;
  description?: string | null;
  state: LiveStreamState;
  bucket_name?: string | null;
  video_id?: string | null;
  sensor_id?: string | null;
  frame_interval: number;
  enable_object_detection: boolean;
  tags: string[];
  stats: LiveStreamStats;
  last_error?: string | null;
  created_ts?: number | null;
  updated_ts?: number | null;
}

export interface LiveStreamListRO {
  count: number;
  streams: LiveStream[];
}

export interface LiveStreamRO {
  stream: LiveStream;
}

/**
 * Create payload.
 *
 * `stream_url` may carry credentials, so this value must never become a Redux
 * action argument - see `streamsApi.createStream`.
 */
export interface LiveStreamCreatePayload {
  stream_url: string;
  stream_name?: string;
  description?: string;
  sensor_id?: string;
  frame_interval?: number;
  enable_object_detection?: boolean;
  tags?: string[];
  start?: boolean;
}

/** Update payload. `stream_url` is absent because the API cannot change it. */
export interface LiveStreamUpdatePayload {
  stream_name?: string;
  description?: string;
  frame_interval?: number;
  enable_object_detection?: boolean;
  tags?: string[];
  state?: LiveStreamState.RUNNING | LiveStreamState.PAUSED;
}

export interface LiveStreamPurgeOptions {
  purge_embeddings?: boolean;
  purge_media?: boolean;
}

export interface LiveStreamFilters {
  state?: LiveStreamState | '';
  tag?: string;
}

export interface StreamsState {
  streams: LiveStream[];
  status: StateActionStatus;
  /** Last load error, surfaced in the modal rather than as a toast. */
  error: string | null;
  filters: LiveStreamFilters;
}

const STREAM_NAMES_KEY = 'vss-stream-names';
const STREAM_NAMES_LIMIT = 200;
let knownStreamNames: Record<string, string> | null = null;

const loadKnownStreamNames = (): Record<string, string> => {
  if (knownStreamNames) return knownStreamNames;
  knownStreamNames = {};
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(STREAM_NAMES_KEY) ?? '{}');
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      for (const [id, name] of Object.entries(parsed)) {
        if (typeof name === 'string' && name) knownStreamNames[id] = name;
      }
    }
  } catch {
    // Corrupt entry: start over.
  }
  return knownStreamNames;
};

/**
 * Remember camera names by id so hits from a camera that was later removed
 * (without purging its embeddings) keep a readable label.
 */
export const rememberStreamNames = (streams: Pick<LiveStream, 'stream_id' | 'stream_name'>[]): void => {
  const names = loadKnownStreamNames();
  let changed = false;
  for (const { stream_id, stream_name } of streams) {
    if (stream_id && stream_name && names[stream_id] !== stream_name) {
      delete names[stream_id];
      names[stream_id] = stream_name;
      changed = true;
    }
  }
  if (!changed) return;
  const ids = Object.keys(names);
  for (const id of ids.slice(0, Math.max(0, ids.length - STREAM_NAMES_LIMIT))) delete names[id];
  try {
    localStorage.setItem(STREAM_NAMES_KEY, JSON.stringify(names));
  } catch {
    // Storage full or unavailable: the in-memory copy still serves this session.
  }
};

/** Test hook: forget the in-memory copy so the next read reloads storage. */
export const resetKnownStreamNames = (): void => {
  knownStreamNames = null;
};

/**
 * Display name for a live result's camera: the registry name, else the name
 * recorded with the hit at ingest, else a name remembered from an earlier
 * session, else a short id label.
 */
export const liveStreamDisplayName = (
  streamId: string,
  streams: LiveStream[] | undefined,
  fallback: (shortId: string) => string,
  recordedName?: string | null,
): string =>
  streams?.find((stream) => stream.stream_id === streamId)?.stream_name ||
  recordedName ||
  loadKnownStreamNames()[streamId] ||
  fallback(streamId.slice(0, 8));
