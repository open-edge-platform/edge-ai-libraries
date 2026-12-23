// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import {
  BadRequestException,
  HttpException,
  HttpStatus,
  Injectable,
  NotFoundException,
} from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { DatastoreService } from 'src/datastore/services/datastore.service';
import { TemplateService } from 'src/language-model/services/template.service';
import { VlmService } from 'src/language-model/services/vlm.service';
import {
  FrameSummary,
  State,
  StateActionStatus,
} from 'src/state-manager/models/state.model';
import { vlmErrorStatus } from 'src/state-manager/queues/chunking.service';
import { StateService } from 'src/state-manager/services/state.service';
import { VlmInputMode } from 'src/video-upload/models/upload.model';
import {
  SUMMARY_VERIFY_LIMITS,
  SummaryVerifyDTO,
  SummaryVerifyRO,
  SummaryVerifySegment,
  VerifyMode,
} from '../models/summary-verify.model';
import { VIDEO_SUMMARY_LIMITS } from '../models/video-summary.model';
import { parseBoolean, textField } from './video-summary.service';

export interface VerifyOptions {
  startSeconds: number;
  endSeconds: number;
  mode: VerifyMode;
  framePrompt?: string;
  includeTranscript: boolean;
  includeDetectedObjects: boolean;
}

interface Segment {
  caption: FrameSummary;
  startSeconds: number;
  endSeconds: number;
}

/**
 * Re-captions segments of an existing summary from the frames it stored, so
 * a caption can be cross-checked on exactly the input it was made from,
 * with the VLM's video modality or as separate images. Nothing is stored.
 */
@Injectable()
export class SummaryVerifyService {
  constructor(
    private $state: StateService,
    private $vlm: VlmService,
    private $template: TemplateService,
    private $dataStore: DatastoreService,
    private $config: ConfigService,
  ) {}

  get maxVideoFrames(): number {
    return (
      this.$config.get<number>('openai.vlmCaptioning.videoMaxFrames') ?? 32
    );
  }

  /** Validates and normalises the request; throws 400 on bad input. */
  parseOptions(body: SummaryVerifyDTO | undefined): VerifyOptions {
    if (body != null && (typeof body !== 'object' || Array.isArray(body))) {
      throw new BadRequestException('Body must be a JSON object');
    }
    const input = body ?? {};
    const startSeconds = parseSeconds(input.startSeconds, 'startSeconds') ?? 0;
    const endSeconds =
      parseSeconds(input.endSeconds, 'endSeconds') ?? Number.POSITIVE_INFINITY;
    if (endSeconds < startSeconds) {
      throw new BadRequestException(
        'endSeconds must be greater than or equal to startSeconds.',
      );
    }

    const mode = (textField(input.mode, 'mode', 16) ??
      VerifyMode.VIDEO) as VerifyMode;
    if (!Object.values(VerifyMode).includes(mode)) {
      throw new BadRequestException(
        `Unknown mode. Use one of: ${Object.values(VerifyMode).join(', ')}.`,
      );
    }

    return {
      startSeconds,
      endSeconds,
      mode,
      framePrompt: textField(
        input.framePrompt,
        'framePrompt',
        VIDEO_SUMMARY_LIMITS.promptMaxLength,
      ),
      includeTranscript: parseBoolean(
        input.includeTranscript,
        'includeTranscript',
        true,
      ),
      includeDetectedObjects: parseBoolean(
        input.includeDetectedObjects,
        'includeDetectedObjects',
        true,
      ),
    };
  }

  async verify(
    stateId: string,
    body: SummaryVerifyDTO | undefined,
  ): Promise<SummaryVerifyRO> {
    const options = this.parseOptions(body);
    const state = this.$state.fetch(stateId);
    if (!state) {
      throw new NotFoundException('Summary not found');
    }

    const segments = this.selectSegments(state, options);
    if (options.mode === VerifyMode.VIDEO) {
      const max = this.maxVideoFrames;
      const tooLong = segments.find((el) => el.caption.frames.length > max);
      if (tooLong) {
        throw new BadRequestException(
          `The segment at ${tooLong.startSeconds}-${tooLong.endSeconds} s has ` +
            `${tooLong.caption.frames.length} frames; video mode sends at most ` +
            `${max} (VLM_VIDEO_MAX_FRAMES). Use mode "image".`,
        );
      }
    }

    const results: SummaryVerifySegment[] = [];
    // One VLM request at a time, so a verification never crowds out the
    // captioning of running summaries.
    for (const segment of segments) {
      results.push(await this.verifySegment(state, segment, options));
    }

    return {
      summaryPipelineId: state.stateId,
      videoId: state.video.videoId,
      mode: options.mode,
      originalMode:
        state.systemConfig.vlmInput === VlmInputMode.VIDEO
          ? VerifyMode.VIDEO
          : VerifyMode.IMAGE,
      model: this.$vlm.getInferenceConfig().model,
      segments: results,
    };
  }

  /** Captioned segments overlapping the range, in time order. */
  selectSegments(state: State, options: VerifyOptions): Segment[] {
    const { chunkDuration } = state.userInputs;
    const captioned = Object.values(state.frameSummaries ?? {}).filter(
      (el) =>
        el.status === StateActionStatus.COMPLETE &&
        el.frames?.length > 0 &&
        el.frames.every((frameId) => state.frames[frameId]?.frameUri),
    );
    if (captioned.length === 0) {
      throw new NotFoundException(
        'This summary has no captioned segments to verify yet.',
      );
    }

    const window = (frameId: string) =>
      Math.max(0, Number(state.frames[frameId]?.chunkId) - 1 || 0) *
      chunkDuration;

    const segments = captioned
      .map((caption) => ({
        caption,
        startSeconds: window(caption.startFrame ?? caption.frames[0]),
        endSeconds:
          window(
            caption.endFrame ?? caption.frames[caption.frames.length - 1],
          ) + chunkDuration,
      }))
      .filter((el) =>
        // A range keeps segments that overlap it; touching an edge is not
        // enough. A single instant keeps the segment that contains it.
        options.startSeconds === options.endSeconds
          ? el.startSeconds <= options.startSeconds &&
            el.endSeconds > options.startSeconds
          : el.startSeconds < options.endSeconds &&
            el.endSeconds > options.startSeconds,
      )
      .sort((a, b) => a.startSeconds - b.startSeconds);

    if (segments.length === 0) {
      const end = Number.isFinite(options.endSeconds)
        ? `${options.endSeconds} s`
        : 'the end';
      throw new NotFoundException(
        `No captioned segment between ${options.startSeconds} s and ${end}.`,
      );
    }
    if (segments.length > SUMMARY_VERIFY_LIMITS.maxSegments) {
      throw new BadRequestException(
        `The range selects ${segments.length} segments; verify at most ` +
          `${SUMMARY_VERIFY_LIMITS.maxSegments} per request. Narrow it with ` +
          'startSeconds and endSeconds.',
      );
    }
    return segments;
  }

  /** Builds the prompt the summary run used for this segment. */
  buildPrompt(state: State, segment: Segment, options: VerifyOptions): string {
    let prompt = options.framePrompt ?? state.systemConfig.framePrompt;

    if (options.includeDetectedObjects) {
      const objects = new Set<string>();
      for (const frameId of segment.caption.frames) {
        for (const obj of state.frames[frameId]?.metadata?.objects ?? []) {
          if (obj.detection?.label) {
            objects.add(obj.detection.label);
          }
        }
      }
      if (objects.size > 0) {
        prompt = this.$template.addDetectedObjects(prompt, objects);
      }
    }

    const transcript = options.includeTranscript
      ? (state.audio?.transcript ?? [])
          .filter(
            (el) =>
              (el.startSeconds >= segment.startSeconds &&
                el.startSeconds <= segment.endSeconds) ||
              (el.endSeconds >= segment.startSeconds &&
                el.endSeconds <= segment.endSeconds),
          )
          .map((el) =>
            [el.id, `${el.startTime} --> ${el.endTime}`, el.text].join('\n'),
          )
          .join('\n\n')
      : '';
    if (transcript) {
      prompt = this.$template.addAudioTranscripts(prompt, transcript);
    }
    return prompt;
  }

  private async verifySegment(
    state: State,
    segment: Segment,
    options: VerifyOptions,
  ): Promise<SummaryVerifySegment> {
    const prompt = this.buildPrompt(state, segment, options);
    const frameIds = [...segment.caption.frames].sort((a, b) => +a - +b);
    const urls = frameIds.map((frameId) =>
      this.$dataStore.getWithURL(state.frames[frameId].frameUri),
    );

    const started = Date.now();
    let caption: string | null;
    try {
      caption =
        options.mode === VerifyMode.VIDEO
          ? await this.$vlm.videoInference(prompt, urls)
          : await this.$vlm.imageInference(prompt, urls);
    } catch (error) {
      throw this.failure(state, segment, options.mode, error);
    }
    if (!caption || !caption.trim()) {
      throw this.failure(
        state,
        segment,
        options.mode,
        new Error('VLM returned an empty caption'),
      );
    }

    return {
      startSeconds: segment.startSeconds,
      endSeconds: segment.endSeconds,
      frameCount: urls.length,
      originalSummary: segment.caption.summary,
      verificationSummary: caption,
      inferenceSeconds: Math.round((Date.now() - started) / 100) / 10,
    };
  }

  /** Passes the VLM server's client errors through; anything else is 502. */
  private failure(
    state: State,
    segment: Segment,
    mode: VerifyMode,
    error: unknown,
  ): HttpException {
    const upstreamStatus = vlmErrorStatus(error);
    const status =
      upstreamStatus && upstreamStatus >= 400 && upstreamStatus < 500
        ? upstreamStatus
        : HttpStatus.BAD_GATEWAY;
    const detail = (error instanceof Error ? error.message : String(error))
      .replace(/^\d{3}\s+/, '')
      .trim();

    return new HttpException(
      {
        statusCode: status,
        message:
          `VLM ${mode} inference failed${upstreamStatus ? ` (HTTP ${upstreamStatus})` : ''} ` +
          `for the segment at ${segment.startSeconds}-${segment.endSeconds} s: ` +
          (detail || 'unknown error'),
        summaryPipelineId: state.stateId,
        ...(upstreamStatus ? { upstreamStatus } : {}),
      },
      status,
    );
  }
}

/** A non-negative number of seconds, sent as a number or numeric text. */
export function parseSeconds(
  value: unknown,
  field: string,
): number | undefined {
  if (value === undefined || value === null || value === '') {
    return undefined;
  }
  const seconds =
    typeof value === 'number'
      ? value
      : typeof value === 'string' && value.trim() !== ''
        ? Number(value)
        : Number.NaN;
  if (!Number.isFinite(seconds) || seconds < 0) {
    throw new BadRequestException(
      `${field} must be a number of seconds, 0 or more.`,
    );
  }
  return seconds;
}
