// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import axios from 'axios';
import { APP_URL } from '../../config';
import { EVAMPipelines, SystemConfigWithMeta, UIState } from '../summary/summary';
import { SummaryPipelineDTO, SummaryPipelinRO } from '../summary/summaryPipeline';
import { Video, VideoRO } from './video';
import type { SettingsValues } from '../settings/settings';

export interface VideoUpdatePayload {
  name?: string;
  tags?: string[];
}

export interface VideoUpdateRO {
  video: Video;
  updatedEmbeddings: number;
}

export interface VideoDeleteRO {
  videoId: string;
  deletedSummaryIds: string[];
}

export interface BatchSubmitRO {
  job_id: string;
  accepted: number;
}

export interface BatchJobStatusRO {
  job_id: string;
  state: string;
  total: number;
  completed: number;
  failed: number;
  items: { identifier: string; video_id?: string; status: string; message?: string }[];
}

export interface ApiError {
  message: string;
  status?: number;
  activeSummaryIds?: string[];
}

export const BATCH_TERMINAL_STATES = ['completed', 'completed_with_errors', 'failed', 'cancelled'];

const videoPath = (videoId: string, ...rest: string[]) =>
  [`${APP_URL}/videos`, encodeURIComponent(videoId), ...rest].join('/');

/** Turns an axios/Nest error into a message the UI can show as-is. */
export const toApiError = (error: unknown, fallback: string): ApiError => {
  if (axios.isAxiosError(error)) {
    const data = error.response?.data as { message?: string | string[]; activeSummaryIds?: string[] } | undefined;
    const message = Array.isArray(data?.message) ? data?.message.join(', ') : data?.message;
    return {
      message: message || error.message || fallback,
      status: error.response?.status,
      activeSummaryIds: data?.activeSummaryIds,
    };
  }
  if (error instanceof Error && error.message) {
    return { message: error.message };
  }
  return { message: fallback };
};

export const videoApi = {
  async update(videoId: string, payload: VideoUpdatePayload) {
    const res = await axios.patch<VideoUpdateRO>(videoPath(videoId), payload);
    return res.data;
  },

  async remove(videoId: string) {
    const res = await axios.delete<VideoDeleteRO>(videoPath(videoId));
    return res.data;
  },

  async copy(videoId: string) {
    const res = await axios.post<VideoRO>(videoPath(videoId, 'copy'));
    return res.data;
  },

  async upload(file: File, tags: string[], onProgress?: (fraction: number) => void, signal?: AbortSignal) {
    const form = new FormData();
    form.append('video', file);
    form.append('name', file.name);
    if (tags.length > 0) {
      form.append('tags', tags.join(','));
    }
    const res = await axios.post<VideoRO>(`${APP_URL}/videos`, form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      onUploadProgress: (event) => onProgress?.(event.progress ?? 0),
      signal,
    });
    return res.data;
  },

  async submitSearchBatch(videoIds: string[]) {
    const res = await axios.post<BatchSubmitRO>(`${APP_URL}/videos/search-embeddings-batch`, {
      videoIds,
    });
    return res.data;
  },

  async searchBatchStatus(jobId: string) {
    const res = await axios.get<BatchJobStatusRO>(
      `${APP_URL}/videos/search-embeddings-jobs/${encodeURIComponent(jobId)}`,
    );
    return res.data;
  },

  async systemConfig() {
    const res = await axios.get<SystemConfigWithMeta>(`${APP_URL}/app/config`);
    return res.data;
  },

  async startSummary(dto: SummaryPipelineDTO) {
    const res = await axios.post<SummaryPipelinRO>(`${APP_URL}/summary`, dto);
    return res.data;
  },

  async summaryState(stateId: string) {
    const res = await axios.get<UIState>(`${APP_URL}/states/${encodeURIComponent(stateId)}`);
    return res.data;
  },
};

/**
 * A summary request with the deployment's default settings, the same values
 * the New summary dialog starts with. `settings` carries the saved defaults
 * that `/app/config` does not (chunking and whether audio is transcribed).
 */
export const defaultSummaryDTO = (
  config: SystemConfigWithMeta,
  video: Video,
  settings?: Pick<SettingsValues, 'chunkDuration' | 'samplingFrame' | 'audioEnabled'>,
): SummaryPipelineDTO => {
  // Fallbacks match the server's defaults (the Balanced preset).
  const chunkDuration = settings?.chunkDuration ?? 18;
  const samplingFrame = settings?.samplingFrame ?? 6;
  const frameOverlap = Number(config.frameOverlap) || 0;
  const produceFinalSummary = config.produceFinalSummary ?? true;

  const dto: SummaryPipelineDTO = {
    videoId: video.videoId,
    title: (video.dataStore?.fileName || video.name || video.videoId).replace(/\.mp4$/i, ''),
    produceFinalSummary,
    evam: {
      evamPipeline:
        config.evamPipeline ??
        (config.meta?.evamPipelines?.[0]?.value as EVAMPipelines | undefined) ??
        EVAMPipelines.OBJECT_DETECTION,
    },
    sampling: {
      chunkDuration,
      samplingFrame,
      frameOverlap,
      multiFrame: samplingFrame + frameOverlap,
    },
    prompts: {
      framePrompt: config.framePrompt,
      summaryMapPrompt: config.summaryMapPrompt,
      summaryReducePrompt: config.summaryReducePrompt,
      summarySinglePrompt: config.summarySinglePrompt,
    },
  };

  if (config.meta?.defaultAudioModel && (settings?.audioEnabled ?? true)) {
    dto.audio = {
      audioModel: config.meta.defaultAudioModel,
      useFullTranscriptSummary: produceFinalSummary && (config.audioUseFullTranscriptSummary ?? false),
    };
  }

  return dto;
};
