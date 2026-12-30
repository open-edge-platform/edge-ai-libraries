// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Video } from 'src/video-upload/models/video.model';

export const VIDEO_NAME_MAX_LENGTH = 255;
// Same limits as data-prep's PATCH /media/{bucket}/{video_id}.
export const VIDEO_TAGS_MAX_COUNT = 100;
export const VIDEO_TAG_MAX_LENGTH = 256;

/** Body of `PATCH /videos/:videoId`, after validation and normalisation. */
export interface VideoUpdateDTO {
  name?: string;
  tags?: string[];
}

export interface VideoUpdateRO {
  video: Video;
  /** Embeddings whose tags were rewritten in the search index. */
  updatedEmbeddings: number;
}

export interface VideoDeleteRO {
  videoId: string;
  /** Summaries removed together with the video. */
  deletedSummaryIds: string[];
}
