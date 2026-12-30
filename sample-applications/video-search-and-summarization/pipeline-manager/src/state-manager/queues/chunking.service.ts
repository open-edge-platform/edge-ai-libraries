// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Injectable, Logger } from '@nestjs/common';
import { EventEmitter2, OnEvent } from '@nestjs/event-emitter';
import { FrameQueueItem } from 'src/evam/models/message-broker.model';
import { AppEvents } from 'src/events/app.events';
import {
  ChunkingFailedEvent,
  FrameCaptionEventDTO,
  PipelineEvents,
  VideoEmbeddingsStatusEvent,
  VideoEvents,
} from 'src/events/Pipeline.events';
import { StateService } from 'src/state-manager/services/state.service';
import { VlmService } from '../../language-model/services/vlm.service';
import { DatastoreService } from 'src/datastore/services/datastore.service';
import { ConfigService } from '@nestjs/config';

import { FeaturesService } from 'src/features/features.service';
import { InferenceCountService } from 'src/language-model/services/inference-count.service';
import { State, StateActionStatus, StateChunkFrame } from '../models/state.model';
import { TemplateService } from 'src/language-model/services/template.service';
import { DataPrepShimService } from 'src/data-prep/services/data-prep-shim.service';
import { DataPrepSummaryDTO } from 'src/data-prep/models/data-prep.models';
import { QueuePolicy } from 'src/config/configuration';
import {
  computeCaptionWindows,
  isIngestionFailed,
  requestOrder,
  retryDelayMs,
} from './queue-order';
import { VlmInputMode } from 'src/video-upload/models/upload.model';

/** HTTP status of a failed VLM call, when the backend answered at all. */
export function vlmErrorStatus(error: unknown): number | undefined {
  const status = (error as { status?: unknown } | null)?.status;
  return typeof status === 'number' ? status : undefined;
}

/** Client errors other than timeouts and rate limits will fail again on retry. */
export function isRetryableVlmError(error: unknown): boolean {
  const status = vlmErrorStatus(error);
  if (status === undefined) {
    return true;
  }
  return status >= 500 || status === 408 || status === 409 || status === 429;
}

export interface CaptionJob extends FrameQueueItem {
  order: number;
  startFrame: number;
  attempts: number;
  notBefore: number;
}

@Injectable()
export class ChunkingService {
  waiting: CaptionJob[] = [];

  processing: CaptionJob[] = [];

  promptingFor = this.$config.get<string>('openai.usecase')! + 'Frames';

  private readonly policy: QueuePolicy =
    this.$config.get<QueuePolicy>('pipeline.queuePolicy') ?? 'fair';

  private readonly maxRetries: number = Number(
    this.$config.get<number>('pipeline.inferenceMaxRetries') ?? 3,
  );

  // Fair policy: the state that got the last slot, so the next goes elsewhere.
  private lastServed: { order: number; stateId: string } | null = null;

  private dispatchScheduled = false;

  constructor(
    private $config: ConfigService,
    private $state: StateService,
    private $vlm: VlmService,
    private $emitter: EventEmitter2,
    private $dataStore: DatastoreService,
    private $searchDataPrep: DataPrepShimService,
    private $feature: FeaturesService,
    private $inferenceCount: InferenceCountService,
    private $template: TemplateService,
  ) {}

  /** Ingestion finished: queue every remaining window, including the last partial one. */
  @OnEvent(PipelineEvents.CHUNKING_COMPLETE)
  prepareFrames(stateIds: string[]) {
    for (const stateId of stateIds) {
      this.queueWindows(stateId, true);
      this.maybeTriggerSummary(stateId, true);
    }
    this.scheduleDispatch();
  }

  /** New frames arrived while ingestion is still running: queue complete windows. */
  @OnEvent(PipelineEvents.FRAMES_ADDED)
  framesAdded(stateId: string) {
    this.queueWindows(stateId, false);
    this.scheduleDispatch();
  }

  /** Audio finished, so windows held back for transcripts can start. */
  @OnEvent(PipelineEvents.CHECK_QUEUE_STATUS)
  queueStatusChanged(stateIds: string[]) {
    for (const stateId of stateIds) {
      this.queueWindows(stateId, false);
    }
    this.scheduleDispatch();
  }

  private queueWindows(stateId: string, final: boolean) {
    const state = this.$state.fetch(stateId);
    if (!state || isIngestionFailed(state)) {
      return;
    }

    // Captions include the transcript of their time span, so captioning
    // before the transcript exists would silently drop the audio context.
    if (!final && !this.isAudioSettled(state)) {
      return;
    }

    const frames = Object.values(state.frames ?? {}).sort(
      (a, b) => +a.frameId - +b.frameId,
    );

    // Mid-ingestion, use only the gap-free run of frames from id 1 so a
    // window is never cut short by a frame that has not arrived yet.
    let available = frames.length;
    if (!final) {
      available = 0;
      while (
        available < frames.length &&
        +frames[available].frameId === available + 1
      ) {
        available++;
      }
    }

    const windows = computeCaptionWindows(
      available,
      Number(state.systemConfig.multiFrame),
      Number(state.systemConfig.frameOverlap),
      Number(state.userInputs.samplingFrame),
      final,
    );

    for (const [start, end] of windows) {
      this.addChunk(
        stateId,
        frames.slice(start, end).map((el) => el.frameId),
      );
    }
  }

  private isAudioSettled(state: State) {
    if (!state.systemConfig.audioModel) {
      return true;
    }
    return (
      !!state.audio && state.audio.status !== StateActionStatus.IN_PROGRESS
    );
  }

  addChunk(stateId: string, frames: string[]) {
    if (frames.length === 0) {
      return;
    }

    const queueKey: string = frames.join('#');

    const state = this.$state.fetch(stateId);
    const existingSummary = state?.frameSummaries?.[queueKey];

    const alreadyQueued =
      this.waiting.some(
        (el) => el.stateId === stateId && el.queueKey === queueKey,
      ) ||
      this.processing.some(
        (el) => el.stateId === stateId && el.queueKey === queueKey,
      );

    if (
      alreadyQueued ||
      existingSummary?.status === StateActionStatus.COMPLETE ||
      existingSummary?.status === StateActionStatus.IN_PROGRESS ||
      existingSummary?.status === StateActionStatus.ERROR
    ) {
      return;
    }

    this.waiting.push({
      stateId,
      frames,
      queueKey,
      order: requestOrder(state),
      startFrame: Math.min(...frames.map((frameId) => +frameId)),
      attempts: 0,
      notBefore: 0,
    });
    this.$state.addFrameSummary(stateId, frames);
  }

  @OnEvent(AppEvents.SUMMARY_REMOVED)
  removeChunking(stateId: string) {
    this.waiting = this.waiting.filter((el) => el.stateId !== stateId);
    this.processing = this.processing.filter((el) => el.stateId !== stateId);
  }

  @OnEvent(PipelineEvents.CHUNKING_FAILED)
  ingestionFailed({ stateId }: ChunkingFailedEvent) {
    this.removeChunking(stateId);
  }

  @OnEvent(AppEvents.INFERENCE_SLOT_RELEASED)
  slotReleased() {
    this.scheduleDispatch();
  }

  /** Coalesces bursts of triggers into one dispatch pass. */
  scheduleDispatch() {
    if (this.dispatchScheduled) {
      return;
    }
    this.dispatchScheduled = true;
    setImmediate(() => {
      this.dispatchScheduled = false;
      this.checkProcessing();
    });
  }

  /** Starts captions until the VLM slots are full or nothing is eligible. */
  @OnEvent(AppEvents.FAST_TICK)
  checkProcessing() {
    if (!this.$vlm.serviceReady) {
      return;
    }

    while (this.$inferenceCount.hasVlmSlots()) {
      const job = this.pickNext(Date.now());
      if (!job) {
        return;
      }
      this.startCaption(job);
    }
  }

  private pickNext(now: number): CaptionJob | null {
    const eligible = this.waiting.filter(
      (job) =>
        job.notBefore <= now &&
        !this.$inferenceCount.shouldVlmYieldToLlm(job.order),
    );
    if (eligible.length === 0) {
      return null;
    }

    const byRequest = (a: CaptionJob, b: CaptionJob) =>
      a.order - b.order ||
      a.stateId.localeCompare(b.stateId) ||
      a.startFrame - b.startFrame;

    let candidates = eligible;
    if (this.policy === 'fair') {
      // Round-robin over requests in request order: take the first request
      // after the one served last, wrapping around to the oldest.
      const last = this.lastServed;
      const after = last
        ? eligible.filter(
            (job) =>
              job.order > last.order ||
              (job.order === last.order && job.stateId > last.stateId),
          )
        : [];
      const pool = after.length > 0 ? after : eligible;
      const first = pool.reduce((a, b) => (byRequest(a, b) <= 0 ? a : b));
      candidates = pool.filter((job) => job.stateId === first.stateId);
    }

    const job = candidates.reduce((a, b) => (byRequest(a, b) <= 0 ? a : b));
    this.lastServed = { order: job.order, stateId: job.stateId };
    this.waiting.splice(this.waiting.indexOf(job), 1);
    return job;
  }

  private startCaption(job: CaptionJob) {
    const { stateId, frames } = job;

    const state = this.$state.fetch(stateId);
    if (!state || isIngestionFailed(state)) {
      return;
    }

    const framesData = frames
      .map((frameId: string) => this.$state.fetchFrame(stateId, frameId))
      .filter((el) => el);

    if (framesData.length === 0) {
      this.retryOrFail(job, 'No frame data available for captioning');
      return;
    }

    this.processing.push(job);

    const queryData = framesData.map((frameData) => {
      return {
        frameData: frameData!,
        query: '',
        imageUrl: this.$dataStore.getWithURL(frameData!.frameUri),
      };
    });

    this.$emitter.emit(PipelineEvents.FRAME_CAPTION_PROCESSING, {
      stateId,
      frameIds: queryData.map((data) => data.frameData.frameId),
      caption: '',
    });

    const vlmInference = this.$vlm.getInferenceConfig();
    this.$state.addImageInferenceConfig(stateId, vlmInference);

    let prompt = state.systemConfig.framePrompt;

    // Process Detected Objects
    const detectedObjects = this.extractDetectedObjects(job, stateId);

    if (detectedObjects.size > 0) {
      prompt = this.$template.addDetectedObjects(prompt, detectedObjects);
    }

    // Process Audio Transcripts
    const transcripts = this.getAudioTranscripts(state, job, '');
    if (transcripts) {
      prompt = this.$template.addAudioTranscripts(prompt, transcripts);
    }

    console.log('Prompting for:', job.queueKey, prompt);

    const videoInput = state.systemConfig.vlmInput === VlmInputMode.VIDEO;
    const frameUrls = queryData.map((el) => el.imageUrl);

    // Inference takes its VLM slot synchronously, before its first await,
    // so the dispatch loop sees the updated count.
    (videoInput
      ? this.$vlm.videoInference(prompt, frameUrls)
      : this.$vlm.imageInference(prompt, frameUrls)
    ).then(
        (res: string | null) => {
          if (!this.processing.includes(job)) {
            return;
          }
          if (!res || !res.trim()) {
            this.retryOrFail(job, 'VLM returned an empty caption');
            return;
          }
          // Completion goes through FRAME_CAPTION_COMPLETE, which removes the
          // job from `processing` and may trigger the summary.
          this.inferenceCompleteHandler(res, stateId, queryData);
        },
        (err: unknown) => {
          Logger.error(
            `Inference error for ${stateId}:${job.queueKey}`,
            err instanceof Error ? err.stack : String(err),
            ChunkingService.name,
          );
          if (videoInput && !isRetryableVlmError(err)) {
            this.failVideoInput(job, err);
            return;
          }
          this.retryOrFail(job, err);
        },
      );
  }

  /**
   * Video input sends whole chunks, so a lost chunk would leave a gap in the
   * summary. Fail the request instead and keep the VLM server's own error
   * text so API clients see why it was rejected.
   */
  private failVideoInput(job: CaptionJob, error: unknown) {
    const { stateId, queueKey } = job;
    this.removeProcessing(stateId, queueKey);

    const state = this.$state.fetch(stateId);
    if (!state || isIngestionFailed(state)) {
      return;
    }

    const status = vlmErrorStatus(error);
    const message = (error instanceof Error ? error.message : String(error))
      .replace(/^\d{3}\s+/, '')
      .trim();

    this.$state.updateFrameSummary(stateId, queueKey, StateActionStatus.ERROR);
    this.$emitter.emit(PipelineEvents.CHUNKING_FAILED, {
      stateId,
      reason: `VLM video inference failed${status ? ` (HTTP ${status})` : ''}: ${message || 'unknown error'}`,
      upstreamStatus: status,
    } satisfies ChunkingFailedEvent);
  }

  private removeProcessing(stateId: string, queueKey: string) {
    const processingIndex = this.processing.findIndex(
      (el) => el.stateId === stateId && el.queueKey === queueKey,
    );

    if (processingIndex > -1) {
      this.processing.splice(processingIndex, 1);
    }
  }

  private retryOrFail(job: CaptionJob, reason: unknown) {
    const message = reason instanceof Error ? reason.message : String(reason);
    const { stateId, queueKey } = job;

    this.removeProcessing(stateId, queueKey);

    const state = this.$state.fetch(stateId);
    if (!state || isIngestionFailed(state) || this.waiting.includes(job)) {
      return;
    }

    job.attempts++;

    if (job.attempts > this.maxRetries) {
      Logger.error(
        `Frame caption ${stateId}:${queueKey} failed after ${job.attempts} attempts: ${message}`,
        undefined,
        ChunkingService.name,
      );
      if (state.systemConfig.vlmInput === VlmInputMode.VIDEO) {
        this.failVideoInput(job, reason);
        return;
      }
      this.$state.updateFrameSummary(stateId, queueKey, StateActionStatus.ERROR);
      this.maybeTriggerSummary(stateId);
      return;
    }

    const delay = retryDelayMs(job.attempts);
    Logger.warn(
      `Retrying frame caption ${stateId}:${queueKey} in ${delay} ms (attempt ${job.attempts}/${this.maxRetries}): ${message}`,
      ChunkingService.name,
    );

    // Back to READY and behind a delay, so a failing backend is not hammered
    // and other requests keep their turn in the meantime.
    this.$state.updateFrameSummary(stateId, queueKey, StateActionStatus.READY);
    job.notBefore = Date.now() + delay;
    this.waiting.push(job);
    setTimeout(() => this.scheduleDispatch(), delay).unref?.();
  }

  /**
   * Emits SUMMARY_TRIGGER once ingestion has finished and no caption for the
   * state is waiting or running. `chunkingDone` covers the CHUNKING_COMPLETE
   * handler, which can run before the status update for the same event.
   */
  private maybeTriggerSummary(stateId: string, chunkingDone = false) {
    const state = this.$state.fetch(stateId);
    if (!state || isIngestionFailed(state)) {
      return;
    }
    if (
      !chunkingDone &&
      state.status.chunking !== StateActionStatus.COMPLETE
    ) {
      return;
    }
    if (this.hasProcessing(stateId)) {
      return;
    }
    this.$emitter.emit(PipelineEvents.SUMMARY_TRIGGER, { stateId });
  }

  private extractDetectedObjects(nextFrame: FrameQueueItem, stateId: string) {
    const detectedObjects = new Set<string>();

    for (const frame of nextFrame.frames) {
      const frameData = this.$state.fetchFrame(stateId, frame);
      if (
        frameData &&
        frameData.metadata &&
        frameData.metadata.objects &&
        frameData.metadata.objects.length > 0
      ) {
        frameData.metadata.objects.forEach((obj) => {
          if (obj.detection && obj.detection.label) {
            detectedObjects.add(obj.detection.label);
          }
        });
      }
    }
    return detectedObjects;
  }

  private inferenceCompleteHandler(
    res: string,
    stateId: string,
    queryData: {
      frameData: StateChunkFrame;
      query: string;
      imageUrl: string;
    }[],
  ) {
    console.log('Response from VLM: ', res);

    const payload = {
      stateId,
      frameIds: queryData.map((el) => el.frameData.frameId),
      caption: res,
    };

    if (this.$feature.embedsChunkCaptions()) {
      this.$emitter.emit(PipelineEvents.CHUNK_SEARCH_EMBEDDINGS, payload);
    }
    this.$emitter.emit(PipelineEvents.FRAME_CAPTION_COMPLETE, payload);
  }

  private getAudioTranscripts(
    state: State,
    nextFrame: FrameQueueItem,
    transcripts: string,
  ) {
    if (state.audio && state.audio.transcript.length > 0) {
      const chunkDuration = state.userInputs.chunkDuration;
      const sampleFrames = +state.userInputs.samplingFrame;

      const sortedFrames = nextFrame.frames.sort((a, b) => +a - +b);

      const firstFrame: number = +sortedFrames[0];
      const lastFrame: number = +sortedFrames[sortedFrames.length - 1];

      // Frame IDs are 1-indexed; map to the chunk's time window
      const startChunk = Math.floor((firstFrame - 1) / sampleFrames);
      const endChunk = Math.floor((lastFrame - 1) / sampleFrames);

      const startTime = startChunk * chunkDuration;
      const endTime = (endChunk + 1) * chunkDuration;

      console.log('IN AUDIO:', startTime, endTime);

      transcripts = state.audio.transcript
        .filter(
          (el) =>
            (el.startSeconds >= startTime && el.startSeconds <= endTime) ||
            (el.endSeconds >= startTime && el.endSeconds <= endTime),
        )
        .map((el) =>
          [el.id, `${el.startTime} --> ${el.endTime}`, el.text].join('\n'),
        )
        .join('\n\n');
    }
    return transcripts;
  }

  public hasProcessing(stateId: string): boolean {
    return (
      this.waiting.some((el) => el.stateId === stateId) ||
      this.processing.some((el) => el.stateId === stateId)
    );
  }

  @OnEvent(PipelineEvents.CHUNK_SEARCH_EMBEDDINGS)
  createChunkSearchEmbeddings(data: FrameCaptionEventDTO) {
    const { stateId, frameIds, caption } = data;

    const state = this.$state.fetch(stateId);
    if (state) {
      const chunkDuration = state.userInputs.chunkDuration;

      const firstFrameId = frameIds[0];
      const lastFrameId = frameIds[frameIds.length - 1];

      const midFrameId: number = Math.floor((+lastFrameId + +firstFrameId) / 2);

      const midFrame = state.frames[midFrameId];
      if (!midFrame) {
        Logger.error(
          `Frame with ID ${midFrameId} not found in state ${stateId}`,
        );
        return;
      }

      // Chunk IDs are 1-based (see UiService.getUiChunk).
      const chunkStartTime = Math.max(0, +midFrame.chunkId - 1) * chunkDuration;
      const chunkEndTime = chunkStartTime + chunkDuration;

      const embeddingDTO: DataPrepSummaryDTO = {
        bucket_name: this.$dataStore.bucket,
        video_id: state.video.videoId,
        video_summary: caption,
        video_start_time: chunkStartTime,
        video_end_time: chunkEndTime,
        tags: state.video.tags,
      };

      this.$searchDataPrep.createEmbeddingsFromSummary(embeddingDTO).subscribe({
        next: () => {
          Logger.log(
            'Search embeddings created for chunk',
            stateId,
            frameIds,
            caption,
          );
          this.$state.searchEmbeddingsCreated(stateId, frameIds.join('#'));
          // Only success is reported: a failed chunk does not make the video
          // unsearchable when its other chunks were embedded.
          this.$emitter.emit(VideoEvents.EMBEDDINGS_STATUS, {
            videoId: state.video.videoId,
            kind: 'textEmbeddings',
            created: true,
          } satisfies VideoEmbeddingsStatusEvent);
        },
        error: (error: any) => {
          Logger.error(
            'Error creating search embeddings for chunk',
            stateId,
            frameIds,
            error,
          );
        },
      });
    }
  }

  @OnEvent(PipelineEvents.FRAME_CAPTION_COMPLETE)
  frameCaptionComplete(data: FrameCaptionEventDTO) {
    const { stateId, frameIds } = data;
    const queueKey = frameIds.join('#');

    this.removeProcessing(stateId, queueKey);
    this.maybeTriggerSummary(stateId);
  }
}
