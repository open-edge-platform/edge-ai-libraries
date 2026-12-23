// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { ApiProperty, ApiPropertyOptional } from '@nestjs/swagger';

export const SUMMARY_VERIFY_LIMITS = {
  /** Segments re-captioned per request; each is one VLM request. */
  maxSegments: 10,
};

export enum VerifyMode {
  VIDEO = 'video',
  IMAGE = 'image',
}

/**
 * Body of POST /summary/{stateId}/verify. Selects the captioned segments of
 * an existing summary by time and re-captions them from their stored frames.
 */
export interface SummaryVerifyDTO {
  startSeconds?: unknown;
  endSeconds?: unknown;
  mode?: unknown;
  framePrompt?: unknown;
  includeTranscript?: unknown;
  includeDetectedObjects?: unknown;
}

export interface SummaryVerifySegment {
  startSeconds: number;
  endSeconds: number;
  frameCount: number;
  originalSummary: string;
  verificationSummary: string;
  inferenceSeconds: number;
}

export interface SummaryVerifyRO {
  summaryPipelineId: string;
  videoId: string;
  mode: VerifyMode;
  originalMode: VerifyMode;
  model: string;
  segments: SummaryVerifySegment[];
}

export class SummaryVerifyDTOSwagger {
  @ApiPropertyOptional({
    description:
      'Start of the time range to verify, in seconds. Every captioned segment that overlaps ' +
      'the range is re-captioned; a segment that only touches an end of it is not. When ' +
      'startSeconds equals endSeconds, the segment containing that instant is used. Defaults to 0.',
    minimum: 0,
    example: 0,
  })
  startSeconds?: number;

  @ApiPropertyOptional({
    description:
      'End of the time range to verify, in seconds. Defaults to the end of the video. ' +
      `At most ${SUMMARY_VERIFY_LIMITS.maxSegments} segments can be verified per request.`,
    minimum: 0,
    example: 10,
  })
  endSeconds?: number;

  @ApiPropertyOptional({
    enum: VerifyMode,
    default: VerifyMode.VIDEO,
    description:
      'How the stored frames are sent to the VLM. "video" sends each segment\'s frames as one ' +
      'video_url frame array (video modality), "image" sends them as separate images. Use the ' +
      'mode the summary was not made with to cross-check it, or the same mode to check that the ' +
      'caption is reproducible.',
  })
  mode?: VerifyMode;

  @ApiPropertyOptional({
    description:
      'Prompt the VLM answers for each segment, at most 20000 characters. Defaults to the ' +
      'frame prompt the summary was made with, so the captions are directly comparable.',
  })
  framePrompt?: string;

  @ApiPropertyOptional({
    default: true,
    description:
      "Add the segment's audio transcript to the prompt, as the summary run did. No effect " +
      'when the summary has no transcript.',
  })
  includeTranscript?: boolean;

  @ApiPropertyOptional({
    default: true,
    description:
      "Add the segment's detected object labels to the prompt, as the summary run did. No " +
      'effect when the summary ran without object detection.',
  })
  includeDetectedObjects?: boolean;
}

export class SummaryVerifySegmentSwagger implements SummaryVerifySegment {
  @ApiProperty({ description: 'Start of the segment, in seconds' })
  startSeconds: number;

  @ApiProperty({ description: 'End of the segment, in seconds' })
  endSeconds: number;

  @ApiProperty({ description: 'Stored frames sent to the VLM' })
  frameCount: number;

  @ApiProperty({ description: 'Caption stored in the summary' })
  originalSummary: string;

  @ApiProperty({ description: 'New caption from the same frames' })
  verificationSummary: string;

  @ApiProperty({ description: 'Time the VLM took for this segment' })
  inferenceSeconds: number;
}

export class SummaryVerifyROSwagger implements SummaryVerifyRO {
  @ApiProperty()
  summaryPipelineId: string;

  @ApiProperty()
  videoId: string;

  @ApiProperty({ enum: VerifyMode, description: 'Mode used for verification' })
  mode: VerifyMode;

  @ApiProperty({
    enum: VerifyMode,
    description: 'Mode the summary was made with',
  })
  originalMode: VerifyMode;

  @ApiProperty({ description: 'VLM that produced the new captions' })
  model: string;

  @ApiProperty({ type: [SummaryVerifySegmentSwagger] })
  segments: SummaryVerifySegment[];
}
