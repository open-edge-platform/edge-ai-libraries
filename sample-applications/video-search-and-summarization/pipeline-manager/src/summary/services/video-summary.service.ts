// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import {
  BadRequestException,
  HttpException,
  HttpStatus,
  Injectable,
  Logger,
  NotFoundException,
  ServiceUnavailableException,
  UnprocessableEntityException,
} from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { OnEvent } from '@nestjs/event-emitter';
import { unlink } from 'fs/promises';
import { EVAMPipelines } from 'src/evam/models/evam.model';
import { AppEvents } from 'src/events/app.events';
import {
  ChunkingFailedEvent,
  PipelineEvents,
} from 'src/events/Pipeline.events';
import { State, StateActionStatus } from 'src/state-manager/models/state.model';
import { StateService } from 'src/state-manager/services/state.service';
import {
  SystemConfig,
  VlmInputMode,
} from 'src/video-upload/models/upload.model';
import { Video, VideoDTO } from 'src/video-upload/models/video.model';
import { AppConfigService } from 'src/video-upload/services/app-config.service';
import { VideoValidatorService } from 'src/video-upload/services/video-validator.service';
import { VideoService } from 'src/video-upload/services/video.service';
import { VIDEO_NAME_MAX_LENGTH } from 'src/video-management/models/video-management.model';
import {
  FRAME_WIDTH_DEFAULT,
  FRAME_WIDTH_MAX,
  FRAME_WIDTH_MIN,
  SummaryPipelineSampling,
} from '../models/summary-pipeline.model';
import {
  SUMMARY_DATA_PLACEHOLDER,
  VIDEO_SUMMARY_LIMITS,
  VideoSummaryDTO,
  VideoSummaryRO,
  VideoSummarySegment,
} from '../models/video-summary.model';

export interface VideoSummaryOptions {
  title?: string;
  name?: string;
  tags: string[];
  chunkDuration: number;
  samplingFrame: number;
  frameWidth: number;
  evamPipeline: EVAMPipelines;
  framePrompt?: string;
  summaryMapPrompt?: string;
  summaryReducePrompt?: string;
  summarySinglePrompt?: string;
  includeAudio: boolean;
  audioModel?: string;
  useFullTranscriptSummary?: boolean;
}

const WAIT_POLL_MS = 1000;

/**
 * POST /summary/video: summarize a video in one pass with a single API call,
 * replacing the upload, POST /summary and polling round trips. It uses the
 * VLM's video modality: frames for each chunk are sent as a single video, and
 * the result is stored as a
 * normal summary state so it also appears in the UI.
 */
@Injectable()
export class VideoSummaryService {
  /** States with a request waiting on them; only these keep a failure status. */
  private waiting = new Set<string>();
  private upstreamStatus = new Map<string, number>();

  constructor(
    private $video: VideoService,
    private $appConfig: AppConfigService,
    private $state: StateService,
    private $validator: VideoValidatorService,
    private $config: ConfigService,
  ) {}

  get maxFrames(): number {
    return (
      this.$config.get<number>('openai.vlmCaptioning.videoMaxFrames') ?? 32
    );
  }

  /** Validates and normalises the request; throws 400 on bad input. */
  parseOptions(body: VideoSummaryDTO): VideoSummaryOptions {
    const samplingFrameMax = Math.min(
      VIDEO_SUMMARY_LIMITS.samplingFrameMax,
      this.maxFrames,
    );

    const { promptMaxLength, textMaxLength } = VIDEO_SUMMARY_LIMITS;
    const evamPipeline = (textField(
      body.evamPipeline,
      'evamPipeline',
      textMaxLength,
    ) ?? EVAMPipelines.BASIC_INGESTION) as EVAMPipelines;
    if (!Object.values(EVAMPipelines).includes(evamPipeline)) {
      throw new BadRequestException(
        `Unknown evamPipeline. Use one of: ${Object.values(EVAMPipelines).join(', ')}.`,
      );
    }

    return {
      title: textField(body.title, 'title', textMaxLength),
      name: textField(body.name, 'name', textMaxLength),
      tags: parseTags(body.tags),
      chunkDuration: parseInteger(
        body.chunkDuration,
        'chunkDuration',
        VIDEO_SUMMARY_LIMITS.chunkDurationMin,
        VIDEO_SUMMARY_LIMITS.chunkDurationMax,
        VIDEO_SUMMARY_LIMITS.chunkDurationDefault,
      ),
      samplingFrame: parseInteger(
        body.samplingFrame,
        'samplingFrame',
        1,
        samplingFrameMax,
        Math.min(VIDEO_SUMMARY_LIMITS.samplingFrameDefault, samplingFrameMax),
      ),
      frameWidth: parseInteger(
        body.frameWidth,
        'frameWidth',
        FRAME_WIDTH_MIN,
        FRAME_WIDTH_MAX,
        FRAME_WIDTH_DEFAULT,
      ),
      evamPipeline,
      framePrompt: textField(body.framePrompt, 'framePrompt', promptMaxLength),
      summaryMapPrompt: summaryPrompt(
        body.summaryMapPrompt,
        'summaryMapPrompt',
      ),
      summaryReducePrompt: summaryPrompt(
        body.summaryReducePrompt,
        'summaryReducePrompt',
      ),
      summarySinglePrompt: summaryPrompt(
        body.summarySinglePrompt,
        'summarySinglePrompt',
      ),
      includeAudio: parseBoolean(body.includeAudio, 'includeAudio', true),
      audioModel: textField(body.audioModel, 'audioModel', textMaxLength),
      useFullTranscriptSummary:
        body.useFullTranscriptSummary === undefined ||
        body.useFullTranscriptSummary === ''
          ? undefined
          : parseBoolean(
              body.useFullTranscriptSummary,
              'useFullTranscriptSummary',
              false,
            ),
    };
  }

  /**
   * Validates the request, uploads the file when one is sent, and creates
   * the summary state. A received file is always removed from local disk.
   */
  async start(
    file: Express.Multer.File | undefined,
    body: VideoSummaryDTO,
  ): Promise<State> {
    let fileHandled = false;
    try {
      const videoId = textField(
        body.videoId,
        'videoId',
        VIDEO_SUMMARY_LIMITS.textMaxLength,
      );
      if (!!file === !!videoId) {
        throw new BadRequestException(
          'Send exactly one of a video file (multipart field "video") or videoId.',
        );
      }

      const options = this.parseOptions(body);
      const audioModel = options.includeAudio
        ? await this.resolveAudioModel(options.audioModel)
        : undefined;

      let video: Video | null;
      if (file) {
        video = await this.uploadFile(file, options);
        fileHandled = true;
      } else {
        video = await this.$video.getVideo(videoId!);
      }
      if (!video) {
        throw new NotFoundException('Video not found');
      }

      return await this.$state.create(
        video,
        options.title ?? video.name,
        this.systemConfig(options, audioModel),
        this.sampling(options),
      );
    } finally {
      // uploadVideo removes the file itself once it is stored.
      if (!fileHandled) {
        await this.discardUpload(file);
      }
    }
  }

  systemConfig(
    options: VideoSummaryOptions,
    audioModel: string | undefined,
  ): SystemConfig {
    const config = this.$appConfig.systemConfig();

    config.vlmInput = VlmInputMode.VIDEO;
    config.frameOverlap = 0;
    config.multiFrame = options.samplingFrame;
    config.evamPipeline = options.evamPipeline;
    config.produceFinalSummary = true;

    if (options.framePrompt) config.framePrompt = options.framePrompt;
    if (options.summaryMapPrompt) {
      config.summaryMapPrompt = options.summaryMapPrompt;
    }
    if (options.summaryReducePrompt) {
      config.summaryReducePrompt = options.summaryReducePrompt;
    }
    if (options.summarySinglePrompt) {
      config.summarySinglePrompt = options.summarySinglePrompt;
    }

    if (audioModel) {
      config.audioModel = audioModel;
      if (options.useFullTranscriptSummary !== undefined) {
        config.audioUseFullTranscriptSummary = options.useFullTranscriptSummary;
      }
    } else {
      delete config.audioModel;
    }

    return config;
  }

  sampling(options: VideoSummaryOptions): SummaryPipelineSampling {
    return {
      chunkDuration: options.chunkDuration,
      samplingFrame: options.samplingFrame,
      frameOverlap: 0,
      multiFrame: options.samplingFrame,
      frameWidth: options.frameWidth,
    };
  }

  /**
   * Polls the state until the summary is complete, fails, or the timeout
   * passes. Failures are thrown with the VLM server's status when it
   * rejected the request.
   */
  async waitForResult(
    stateId: string,
    timeoutSeconds: number,
  ): Promise<VideoSummaryRO> {
    this.waiting.add(stateId);
    try {
      const deadline = Date.now() + timeoutSeconds * 1000;
      for (;;) {
        const state = this.$state.fetch(stateId);
        if (!state) {
          throw new NotFoundException(
            'The summary was removed before it finished.',
          );
        }

        const result = this.result(state);
        if (result.status === 'complete') {
          return result;
        }
        if (isFailed(state)) {
          throw this.failure(state);
        }
        if (Date.now() >= deadline) {
          return { ...result, status: 'inProgress' };
        }
        await sleep(WAIT_POLL_MS);
      }
    } finally {
      this.waiting.delete(stateId);
      this.upstreamStatus.delete(stateId);
    }
  }

  result(state: State): VideoSummaryRO {
    const base = {
      summaryPipelineId: state.stateId,
      videoId: state.video.videoId,
    };

    if (state.status.summarizing !== StateActionStatus.COMPLETE) {
      return { ...base, status: 'queued' };
    }

    return {
      ...base,
      status: 'complete',
      summary: state.summary ?? '',
      segments: this.segments(state),
    };
  }

  /** Chunk captions in time order, timed the same way as the UI. */
  segments(state: State): VideoSummarySegment[] {
    const { chunkDuration } = state.userInputs;

    return Object.values(state.frameSummaries)
      .filter((el) => el.status === StateActionStatus.COMPLETE)
      .map((el) => {
        const chunkId = Number(state.frames[el.startFrame]?.chunkId);
        const startSeconds = Number.isFinite(chunkId)
          ? Math.max(0, chunkId - 1) * chunkDuration
          : 0;
        return {
          startSeconds,
          endSeconds: startSeconds + chunkDuration,
          summary: el.summary,
        };
      })
      .sort((a, b) => a.startSeconds - b.startSeconds);
  }

  @OnEvent(PipelineEvents.CHUNKING_FAILED)
  chunkingFailed({ stateId, upstreamStatus }: ChunkingFailedEvent) {
    if (this.waiting.has(stateId) && upstreamStatus) {
      this.upstreamStatus.set(stateId, upstreamStatus);
    }
  }

  @OnEvent(AppEvents.SUMMARY_REMOVED)
  summaryRemoved(stateId: string) {
    this.upstreamStatus.delete(stateId);
  }

  private failure(state: State): HttpException {
    const upstreamStatus = this.upstreamStatus.get(state.stateId);
    // Pass the VLM server's client errors through; anything else is a gateway failure.
    const status =
      upstreamStatus && upstreamStatus >= 400 && upstreamStatus < 500
        ? upstreamStatus
        : HttpStatus.BAD_GATEWAY;

    return new HttpException(
      {
        statusCode: status,
        message: state.lastError || 'Video summary failed.',
        summaryPipelineId: state.stateId,
        videoId: state.video.videoId,
        ...(upstreamStatus ? { upstreamStatus } : {}),
      },
      status,
    );
  }

  private async resolveAudioModel(
    requested: string | undefined,
  ): Promise<string> {
    const { meta } = await this.$appConfig.systemConfigWithMeta();
    const models = meta.audioModels ?? [];

    if (models.length === 0) {
      throw new ServiceUnavailableException(
        'Audio transcription is not available. Send includeAudio=false to summarize without audio.',
      );
    }

    if (requested) {
      if (!models.some((m) => m.model_id === requested)) {
        throw new BadRequestException(
          `Unknown audioModel. Use one of: ${models.map((m) => m.model_id).join(', ')}.`,
        );
      }
      return requested;
    }

    return meta.defaultAudioModel ?? models[0].model_id;
  }

  private async uploadFile(
    file: Express.Multer.File,
    options: VideoSummaryOptions,
  ): Promise<Video | null> {
    if (!(await this.$validator.isStreamable(file.path))) {
      throw new UnprocessableEntityException(
        'The video file is not streamable. Please upload a streamable MP4 video.',
      );
    }

    const name = (options.name || file.originalname || file.filename).slice(
      0,
      VIDEO_NAME_MAX_LENGTH,
    );
    const videoData: VideoDTO = { name, tagsArray: options.tags };

    const videoId = await this.$video.uploadVideo(
      file.path,
      file.originalname,
      videoData,
    );
    return this.$video.getVideo(videoId);
  }

  /** Removes a received file that will not be uploaded. */
  async discardUpload(file: Express.Multer.File | undefined) {
    if (!file) {
      return;
    }
    try {
      await unlink(this.$validator.resolveSafeUploadPath(file.path));
    } catch (error) {
      if ((error as NodeJS.ErrnoException)?.code !== 'ENOENT') {
        Logger.warn(
          `Could not remove uploaded file: ${String(error)}`,
          VideoSummaryService.name,
        );
      }
    }
  }
}

function isFailed(state: State): boolean {
  return (
    state.status.chunking === StateActionStatus.ERROR ||
    state.status.summarizing === StateActionStatus.ERROR
  );
}

/** Optional text field: absent or blank is undefined; wrong type or too long is a 400. */
export function textField(
  value: unknown,
  field: string,
  maxLength: number,
): string | undefined {
  if (value === undefined || value === null) {
    return undefined;
  }
  if (typeof value !== 'string') {
    throw new BadRequestException(`${field} must be text.`);
  }
  const trimmed = value.trim();
  if (trimmed.length > maxLength) {
    throw new BadRequestException(
      `${field} must be at most ${maxLength} characters.`,
    );
  }
  return trimmed || undefined;
}

/**
 * A custom summary prompt is a template: the chunk captions replace
 * `%data%`, so a prompt without it would summarize nothing.
 */
export function summaryPrompt(
  value: unknown,
  field: string,
): string | undefined {
  const prompt = textField(value, field, VIDEO_SUMMARY_LIMITS.promptMaxLength);
  if (prompt !== undefined && !prompt.includes(SUMMARY_DATA_PLACEHOLDER)) {
    throw new BadRequestException(
      `${field} must contain the ${SUMMARY_DATA_PLACEHOLDER} placeholder, where the chunk captions are inserted.`,
    );
  }
  return prompt;
}

/** Tags as one comma-separated string or a repeated field. */
export function parseTags(value: unknown): string[] {
  if (value === undefined || value === null) {
    return [];
  }
  const parts = Array.isArray(value) ? value : [value];
  if (parts.some((part) => typeof part !== 'string')) {
    throw new BadRequestException(
      'tags must be comma-separated text or a list of text.',
    );
  }
  const tags = (parts as string[])
    .flatMap((part) => part.split(','))
    .map((tag) => tag.trim())
    .filter(Boolean);
  const tooLong = tags.find(
    (tag) => tag.length > VIDEO_SUMMARY_LIMITS.textMaxLength,
  );
  if (tooLong) {
    throw new BadRequestException(
      `Each tag must be at most ${VIDEO_SUMMARY_LIMITS.textMaxLength} characters.`,
    );
  }
  return [...new Set(tags)];
}

export function parseInteger(
  value: unknown,
  field: string,
  min: number,
  max: number,
  fallback: number,
): number {
  if (value === undefined || value === null || value === '') {
    return fallback;
  }
  const parsed = typeof value === 'string' ? Number(value.trim()) : value;
  if (
    typeof parsed !== 'number' ||
    !Number.isInteger(parsed) ||
    parsed < min ||
    parsed > max
  ) {
    throw new BadRequestException(
      `${field} must be an integer from ${min} to ${max}.`,
    );
  }
  return parsed;
}

export function parseBoolean(
  value: unknown,
  field: string,
  fallback: boolean,
): boolean {
  if (value === undefined || value === null || value === '') {
    return fallback;
  }
  if (typeof value === 'boolean') {
    return value;
  }
  if (typeof value === 'string') {
    const normalised = value.trim().toLowerCase();
    if (normalised === 'true') return true;
    if (normalised === 'false') return false;
  }
  throw new BadRequestException(`${field} must be true or false.`);
}

function sleep(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
