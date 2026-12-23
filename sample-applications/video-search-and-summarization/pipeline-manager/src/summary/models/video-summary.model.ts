// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { ApiProperty, ApiPropertyOptional } from '@nestjs/swagger';
import { EVAMPipelines } from 'src/evam/models/evam.model';

/** Bounds the video-ingestion pipelines accept for a chunk. */
export const VIDEO_SUMMARY_LIMITS = {
  chunkDurationMin: 2,
  chunkDurationMax: 60,
  chunkDurationDefault: 30,
  samplingFrameMax: 64,
  samplingFrameDefault: 16,
  waitTimeoutDefault: 600,
  waitTimeoutMax: 3600,
  promptMaxLength: 20000,
  textMaxLength: 255,
};

/** Where a summary prompt template receives the chunk captions. */
export const SUMMARY_DATA_PLACEHOLDER = '%data%';

/**
 * Body of POST /summary/video. Sent either as multipart/form-data with a
 * `video` file, or as JSON with the `videoId` of an uploaded video. Multipart
 * fields arrive as strings, so numbers and booleans are parsed by the service.
 */
export interface VideoSummaryDTO {
  videoId?: string;
  name?: string;
  tags?: string | string[];
  title?: string;
  chunkDuration?: number | string;
  samplingFrame?: number | string;
  frameWidth?: number | string;
  evamPipeline?: string;
  framePrompt?: string;
  summaryMapPrompt?: string;
  summaryReducePrompt?: string;
  summarySinglePrompt?: string;
  includeAudio?: boolean | string;
  audioModel?: string;
  useFullTranscriptSummary?: boolean | string;
}

export class VideoSummaryDTOSwagger implements VideoSummaryDTO {
  @ApiPropertyOptional({
    description:
      'MP4 file (.mp4 only) to upload and summarize in this one call (multipart/form-data). The file must be ' +
      'streamable (moov atom before mdat). Send either this or videoId.',
    type: 'string',
    format: 'binary',
  })
  video?: any;

  @ApiPropertyOptional({
    description:
      'ID of a video already uploaded with POST /videos, sent as JSON. Send either this or video.',
  })
  videoId?: string;

  @ApiPropertyOptional({
    description:
      'Name for the uploaded video in the video library. Defaults to the file name. Metadata only.',
  })
  name?: string;

  @ApiPropertyOptional({
    description:
      'Comma-separated tags for the uploaded video, used to filter the library and search. ' +
      'The field can also be repeated, once per tag. Metadata only.',
  })
  tags?: string;

  @ApiPropertyOptional({
    description:
      'Title shown for the summary in the summary list. Defaults to the video name. Metadata only.',
  })
  title?: string;

  @ApiPropertyOptional({
    description:
      `Seconds of video per chunk (${VIDEO_SUMMARY_LIMITS.chunkDurationMin}-${VIDEO_SUMMARY_LIMITS.chunkDurationMax}). ` +
      'Each chunk is one VLM request and one segment in the response, so this sets the time ' +
      'resolution of the result: shorter chunks give finer-grained segments and catch brief ' +
      'events, but mean more VLM requests and a longer run.',
    default: VIDEO_SUMMARY_LIMITS.chunkDurationDefault,
  })
  chunkDuration?: number;

  @ApiPropertyOptional({
    description:
      'Frames sampled evenly from each chunk and sent to the VLM as one video. More frames capture ' +
      'more motion and short actions within a chunk, but add tokens and latency per request. ' +
      `At most ${VIDEO_SUMMARY_LIMITS.samplingFrameMax} and VLM_VIDEO_MAX_FRAMES (otherwise 400); the VLM ` +
      'server can also reject values above its own video frame limit.',
    default: VIDEO_SUMMARY_LIMITS.samplingFrameDefault,
  })
  samplingFrame?: number;

  @ApiPropertyOptional({
    description:
      'Width in pixels each frame is scaled to before inference (160-800), keeping the aspect ratio. ' +
      'Resolution is the main cost driver: larger frames keep fine detail such as text and small ' +
      'objects, smaller frames are much faster.',
    default: 480,
  })
  frameWidth?: number;

  @ApiPropertyOptional({
    enum: EVAMPipelines,
    description:
      'Frame ingestion pipeline. video_ingestion only samples frames; object_detection also runs a ' +
      'detector and adds the detected object labels to each chunk prompt, which grounds the ' +
      'descriptions in what was detected at some extra ingestion time.',
    default: EVAMPipelines.BASIC_INGESTION,
  })
  evamPipeline?: string;

  @ApiPropertyOptional({
    description:
      'Prompt the VLM answers for each chunk; steers what the segment descriptions focus on. ' +
      'Defaults to the saved frame prompt.',
  })
  framePrompt?: string;

  @ApiPropertyOptional({
    description:
      'Prompt that condenses groups of chunk descriptions when there are too many to summarize at once. ' +
      'Must contain %data%, where the descriptions are inserted. Defaults to the saved prompt.',
  })
  summaryMapPrompt?: string;

  @ApiPropertyOptional({
    description:
      'Prompt that merges the condensed groups into the final summary. ' +
      'Must contain %data%, where the condensed groups are inserted. Defaults to the saved prompt.',
  })
  summaryReducePrompt?: string;

  @ApiPropertyOptional({
    description:
      'Prompt that turns all chunk descriptions into the final summary in one step when they fit; ' +
      'sets the style and focus of the final summary. Must contain %data%, where the descriptions ' +
      'are inserted. Defaults to the saved prompt.',
  })
  summarySinglePrompt?: string;

  @ApiPropertyOptional({
    description:
      'Transcribe the audio track and add the matching transcript to each chunk prompt, so speech and ' +
      'narration shape the summary. Adds transcription time. Fails with 503 when no audio model is ' +
      'available; send false for silent videos or to skip it.',
    default: true,
  })
  includeAudio?: boolean;

  @ApiPropertyOptional({
    description:
      'Transcription model; larger models are more accurate but slower. Defaults to the audio service default model.',
  })
  audioModel?: string;

  @ApiPropertyOptional({
    description:
      'Also summarize the whole transcript and merge it into the final summary. Useful for ' +
      'speech-heavy videos such as talks; adds one more LLM request.',
  })
  useFullTranscriptSummary?: boolean;
}

export type VideoSummaryStatus = 'queued' | 'inProgress' | 'complete';

export interface VideoSummarySegment {
  startSeconds: number;
  endSeconds: number;
  summary: string;
}

export interface VideoSummaryRO {
  summaryPipelineId: string;
  videoId: string;
  status: VideoSummaryStatus;
  summary?: string;
  segments?: VideoSummarySegment[];
}

export class VideoSummarySegmentSwagger implements VideoSummarySegment {
  @ApiProperty()
  startSeconds: number;

  @ApiProperty()
  endSeconds: number;

  @ApiProperty({ description: 'VLM description of this chunk' })
  summary: string;
}

export class VideoSummaryROSwagger implements VideoSummaryRO {
  @ApiProperty({
    description: 'Summary state ID; poll GET /summary/{id} for progress',
  })
  summaryPipelineId: string;

  @ApiProperty()
  videoId: string;

  @ApiProperty({ enum: ['queued', 'inProgress', 'complete'] })
  status: VideoSummaryStatus;

  @ApiPropertyOptional({ description: 'Final summary, when complete' })
  summary?: string;

  @ApiPropertyOptional({ type: [VideoSummarySegmentSwagger] })
  segments?: VideoSummarySegment[];
}
