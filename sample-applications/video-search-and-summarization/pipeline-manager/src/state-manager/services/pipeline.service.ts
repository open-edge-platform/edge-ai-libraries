// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Injectable, Logger } from '@nestjs/common';
import { StateService } from './state.service';
import { DatastoreService } from 'src/datastore/services/datastore.service';
import { EventEmitter2, OnEvent } from '@nestjs/event-emitter';
import {
  ChunkingFailedEvent,
  FrameCaptionEventDTO,
  PipelineDTOBase,
  PipelineEvents,
  PipelineUploadToDS,
  SummaryCompleteRO,
  SummaryStreamChunk,
} from 'src/events/Pipeline.events';
import { ChunkQueue } from 'src/evam/models/message-broker.model';
import { EVAMPipelines } from 'src/evam/models/evam.model';
import { EvamService } from 'src/evam/services/evam.service';
import { lastValueFrom } from 'rxjs';
import { ChunkingService } from 'src/state-manager/queues/chunking.service';
import { StateActionStatus } from '../models/state.model';
import { retryDelayMs } from '../queues/queue-order';
import { ConfigService } from '@nestjs/config';

import { LocalstoreService } from 'src/datastore/services/localstore.service';
import { unlinkSync } from 'fs';
import { AudioQueueService } from '../queues/audio-queue.service';
import { AudioService } from 'src/audio/services/audio.service';
import { VlmService } from 'src/language-model/services/vlm.service';
import { LlmService } from 'src/language-model/services/llm.service';

@Injectable()
export class PipelineService {
  constructor(
    private $state: StateService,
    private $dataStore: DatastoreService,
    private $localStore: LocalstoreService,
    private $event: EventEmitter2,
    private $evam: EvamService,
    private $audio: AudioService,
    private $chunking: ChunkingService,
    private $audioQueue: AudioQueueService,
    private $vlm: VlmService,
    private $llm: LlmService,
    private $config: ConfigService,
  ) {}

  private readonly startAttempts =
    1 + Number(this.$config.get<number>('pipeline.inferenceMaxRetries') ?? 3);

  @OnEvent(PipelineEvents.CHUNKING_COMPLETE)
  async chunkingComplete(states: string[]) {
    for (const stateId of states) {
      this.$state.updateChunkingStatus(stateId, StateActionStatus.COMPLETE);
      // A restart after this point resumes captioning instead of re-ingesting.
      void this.$state.saveToDB(stateId);
    }
  }

  @OnEvent(PipelineEvents.CHUNKING_FAILED)
  chunkingFailed({ stateId, reason }: ChunkingFailedEvent) {
    this.$state.markIngestionFailed(stateId, reason);
  }

  @OnEvent(PipelineEvents.CHECK_QUEUE_STATUS)
  async checkQueueStatus(stateId: string[]) {
    const notInProgress: string[] = stateId.reduce(
      (acc: string[], stateId: string) => {
        const state = this.$state.fetch(stateId);
        if (
          !state ||
          state.status.chunking === StateActionStatus.ERROR ||
          state.status.chunking === StateActionStatus.COMPLETE
        ) {
          return acc;
        }

        const evamInProgress = this.$evam.isChunkingInProgress(stateId);
        const audioInProgress = this.$audioQueue.isAudioProcessing(stateId);

        // Mark video chunking complete independently of audio
        if (!evamInProgress) {
          this.$state.updateVideoChunkingStatus(stateId, StateActionStatus.COMPLETE);
        }

        if (!evamInProgress && !audioInProgress) {
          acc.push(stateId);
        }

        return acc;
      },
      [],
    );

    if (notInProgress.length > 0) {
      this.$event.emit(PipelineEvents.CHUNKING_COMPLETE, notInProgress);
    }
  }

  // @OnEvent(PipelineEvents.UPLOAD_TO_DATASTORE)
  // async startPipeline(payload: PipelineUploadToDS) {
  //   const state = this.$state.fetch(payload.stateId);
  //   if (state) {
  //     this.$state.updateDataStoreUploadStatus(
  //       payload.stateId,
  //       StateActionStatus.IN_PROGRESS,
  //     );

  //     try {
  //       const { stateId, fileInfo } = payload;

  //       const { objectPath, fileExtn } = this.$dataStore.getObjectName(
  //         stateId,
  //         fileInfo.originalname,
  //       );

  //       const res = await this.$dataStore.uploadFile(objectPath, fileInfo.path);
  //       console.log('uploaded to datastore', res);

  //       this.$state.updateDataStoreUploadStatus(
  //         stateId,
  //         StateActionStatus.COMPLETE,
  //       );

  //       this.$event.emit(PipelineEvents.UPLOAD_TO_DATASTORE_COMPLETE, stateId);
  //       this.$state.updateChunkingStatus(stateId, StateActionStatus.READY);
  //     } catch (error) {
  //       console.log(PipelineEvents.UPLOAD_TO_DATASTORE, 'ERROR', error);
  //     }
  //   }
  // }

  @OnEvent(PipelineEvents.CHUNKING_TRIGGERED)
  chunkingTriggered({ stateId }: { stateId: string }) {
    this.$state.updateChunkingStatus(stateId, StateActionStatus.IN_PROGRESS);
    this.$state.updateVideoChunkingStatus(stateId, StateActionStatus.IN_PROGRESS);
  }

  @OnEvent(PipelineEvents.INGESTION_START)
  async triggerChunking(stateId: string) {
    const state = this.$state.fetch(stateId);
    if (!state) {
      return;
    }

    if (!state.video.dataStore) {
      this.$event.emit(PipelineEvents.CHUNKING_FAILED, {
        stateId,
        reason: 'The video is not available in the datastore',
      } satisfies ChunkingFailedEvent);
      return;
    }

    const videoUrl = this.$dataStore.getObjectURL(state.video.url);

    this.$evam.markStarting(stateId);
    this.$event.emit(PipelineEvents.CHUNKING_TRIGGERED, { stateId });
    if (state.systemConfig.audioModel) {
      this.$event.emit(PipelineEvents.AUDIO_TRIGGERED, stateId);
    }

    // Only the object detection pipeline runs a detection model. Simple
    // ingestion does not, so leaving objectDetection unset keeps the UI
    // from advertising a model that was never used.
    if (state.systemConfig.evamPipeline === EVAMPipelines.OBJECT_DETECTION) {
      this.$state.addEVAMInferenceConfig(
        stateId,
        this.$evam.getInferenceConfig(),
      );
    }

    // Pre-populate VLM and LLM inference configs so UI shows model info upfront
    if (this.$vlm.serviceReady) {
      this.$state.addImageInferenceConfig(
        stateId,
        this.$vlm.getInferenceConfig(),
      );
    }
    if (this.$llm.serviceReady) {
      this.$state.addTextInferenceConfig(
        stateId,
        this.$llm.getInferenceConfig(),
      );
    }

    let lastError: unknown;
    for (let attempt = 1; attempt <= this.startAttempts; attempt++) {
      try {
        const res = await lastValueFrom(
          this.$evam.startChunkingStub(
            stateId,
            videoUrl,
            state.userInputs,
            state.systemConfig.evamPipeline,
          ),
        );
        if (!res.data) {
          throw new Error('EVAM returned no pipeline id');
        }

        if (!this.$state.exists(stateId)) {
          // Removed while the start request was in flight.
          this.$evam.clearStarting(stateId);
          void this.$evam.abortPipeline(res.data);
          return;
        }

        this.$evam.addStateToProgress(stateId, res.data);
        this.$state.updateEVAM(stateId, res.data);
        void this.$state.saveToDB(stateId);
        return;
      } catch (error) {
        lastError = error;
        Logger.warn(
          `Starting video ingestion for ${stateId} failed (attempt ${attempt}/${this.startAttempts}): ${(error as Error)?.message}`,
          PipelineService.name,
        );
        if (attempt < this.startAttempts && this.$state.exists(stateId)) {
          await this.delay(retryDelayMs(attempt));
        }
      }
      if (!this.$state.exists(stateId)) {
        this.$evam.clearStarting(stateId);
        return;
      }
    }

    this.$evam.clearStarting(stateId);
    this.$event.emit(PipelineEvents.CHUNKING_FAILED, {
      stateId,
      reason: `Video ingestion could not start: ${(lastError as Error)?.message ?? 'unknown error'}`,
    } satisfies ChunkingFailedEvent);
  }

  protected delay(ms: number) {
    return new Promise<void>((resolve) => setTimeout(resolve, ms));
  }

  @OnEvent(PipelineEvents.CHUNK_RECEIVED)
  async triggerChunkCaptioning(chunkData: ChunkQueue) {
    const stateId = chunkData.evamIdentifier;
    this.$state.addChunk(stateId, chunkData);
  }

  @OnEvent(PipelineEvents.FRAME_CAPTION_PROCESSING)
  frameCaptionProgress(payload: FrameCaptionEventDTO) {
    const { stateId, frameIds } = payload;

    const frameKey = frameIds.join('#');

    this.$state.updateFrameSummary(
      stateId,
      frameKey,
      StateActionStatus.IN_PROGRESS,
    );
  }

  @OnEvent(PipelineEvents.FRAME_CAPTION_COMPLETE)
  updateFrameCaption(payload: FrameCaptionEventDTO) {
    const { caption, stateId, frameIds } = payload;
    const frameKey = frameIds.join('#');
    this.$state.updateFrameSummary(
      stateId,
      frameKey,
      StateActionStatus.COMPLETE,
      caption,
    );

    // const anyIncomplete = this.$chunking.hasProcessing(stateId);
    // console.log(`anyIncomplete:${anyIncomplete}`)

    // if (!anyIncomplete) {
    //   this.$event.emit(PipelineEvents.SUMMARY_TRIGGER, { stateId });
    // }
  }

  @OnEvent(PipelineEvents.SUMMARY_TRIGGER)
  summaryTrigger({ stateId }: PipelineDTOBase) {
    const state = this.$state.fetch(stateId);
    if (
      state?.status.summarizing === StateActionStatus.ERROR ||
      state?.status.summarizing === StateActionStatus.COMPLETE
    ) {
      return;
    }
    this.$state.updateSummaryStatus(stateId, StateActionStatus.READY);
  }

  @OnEvent(PipelineEvents.SUMMARY_PROCESSING)
  summaryProcessing({ stateId }: PipelineDTOBase) {
    this.$state.updateSummaryStatus(stateId, StateActionStatus.IN_PROGRESS);
  }

  @OnEvent(PipelineEvents.SUMMARY_STREAM)
  summaryStream({ stateId, streamChunk }: SummaryStreamChunk) {
    this.$state.addSummaryStream(stateId, streamChunk);
  }

  @OnEvent(PipelineEvents.SUMMARY_COMPLETE)
  summaryComplete({ stateId, summary }: SummaryCompleteRO) {
    console.log(' SUMMARY COMPLETE PIPELINE', stateId, summary);
    this.$state.summaryComplete(stateId, summary);
  }
}
