// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { HttpService } from '@nestjs/axios';
import { Injectable, Logger } from '@nestjs/common';
import {
  ChunkingRequestDTO,
  EvamPipelineOption,
  EVAMPipelineRO,
  EVAMPipelines,
} from '../models/evam.model';
import { ConfigService } from '@nestjs/config';

import { DateTime } from 'luxon';
import { EventEmitter2, OnEvent } from '@nestjs/event-emitter';
import { AppEvents } from 'src/events/app.events';
import { lastValueFrom } from 'rxjs';
import { AxiosError } from 'axios';
import {
  ChunkingFailedEvent,
  PipelineEvents,
} from 'src/events/Pipeline.events';
import { ModelInfo } from 'src/state-manager/models/state.model';
import {
  FRAME_WIDTH_DEFAULT,
  SummaryPipelineSampling,
} from 'src/summary/models/summary-pipeline.model';

// At the 5 s status tick this is about one minute of EVAM being unreachable.
const MAX_STATUS_FAILURES = 12;

export interface ChunkingProgress {
  stateId: string;
  pipelineId: string;
}

@Injectable()
export class EvamService {
  private host: string = this.$config.get('evam.host')!;
  private pipelinePort: number =
    +this.$config.get<number>('evam.pipelinePort')!;
  private publishPort: number = +this.$config.get<number>('evam.publishPort')!;
  private videoTopic: string = this.$config.get('evam.videoTopic')!;

  inProgress: Map<string, ChunkingProgress> = new Map<
    string,
    ChunkingProgress
  >();

  private checkingStatus = false;

  // Consecutive failed status reads per pipeline (network errors, 5xx).
  private statusFailures = new Map<string, number>();

  // States whose pipeline start request has not returned yet.
  private starting = new Set<string>();

  constructor(
    private $http: HttpService,
    private $config: ConfigService,
    private $emitter: EventEmitter2,
  ) {}

  getVideoTimeStamp(): string {
    const format: string = this.$config.get('evam.datetimeFormat')!;
    return DateTime.now().toFormat(format);
  }

  async getPipelineStatus(pipelineId: string) {
    const api = `http://${this.host}:${this.pipelinePort}/pipelines/${pipelineId}`;
    return lastValueFrom(this.$http.get<EVAMPipelineRO>(api));
  }

  @OnEvent(AppEvents.TICK)
  async checkChunkingStatus() {
    if (this.checkingStatus) {
      return;
    }
    this.checkingStatus = true;

    try {
      const tracked = [...this.inProgress.values()];
      // One unreachable or failed pipeline must not hide the others' status.
      const results = await Promise.allSettled(
        tracked.map(({ pipelineId }) => this.getPipelineStatus(pipelineId)),
      );

      const completeStates: string[] = [];

      results.forEach((result, index) => {
        const { pipelineId, stateId } = tracked[index];
        if (!this.inProgress.has(pipelineId)) {
          return;
        }

        if (result.status === 'fulfilled') {
          const pipelineState = result.value.data?.state;
          if (pipelineState === 'COMPLETED') {
            this.untrack(pipelineId);
            completeStates.push(stateId);
          } else if (pipelineState === 'ERROR' || pipelineState === 'ABORTED') {
            this.untrack(pipelineId);
            this.fail(
              stateId,
              `Video ingestion pipeline ended in state ${pipelineState}`,
            );
          } else {
            this.statusFailures.delete(pipelineId);
          }
          return;
        }

        const httpStatus = (result.reason as AxiosError)?.response?.status;
        if (httpStatus === 404) {
          this.untrack(pipelineId);
          this.fail(stateId, 'Video ingestion pipeline no longer exists');
          return;
        }

        const failures = (this.statusFailures.get(pipelineId) ?? 0) + 1;
        if (failures >= MAX_STATUS_FAILURES) {
          this.untrack(pipelineId);
          this.fail(
            stateId,
            `Video ingestion status was unreachable ${failures} times in a row`,
          );
        } else {
          this.statusFailures.set(pipelineId, failures);
        }
      });

      if (completeStates.length > 0) {
        this.$emitter.emit(PipelineEvents.CHECK_QUEUE_STATUS, completeStates);
      }
    } catch (error) {
      Logger.error('EVAM status check failed', error, EvamService.name);
    } finally {
      this.checkingStatus = false;
    }
  }

  private untrack(pipelineId: string) {
    this.inProgress.delete(pipelineId);
    this.statusFailures.delete(pipelineId);
  }

  private fail(stateId: string, reason: string) {
    Logger.error(`${reason} (state ${stateId})`, undefined, EvamService.name);
    this.$emitter.emit(PipelineEvents.CHUNKING_FAILED, {
      stateId,
      reason,
    } satisfies ChunkingFailedEvent);
  }

  /** Best effort: asks EVAM to stop a pipeline nobody is waiting for anymore. */
  async abortPipeline(pipelineId: string) {
    const api = `http://${this.host}:${this.pipelinePort}/pipelines/${pipelineId}`;
    try {
      await lastValueFrom(this.$http.delete(api));
    } catch (error) {
      const status = (error as AxiosError)?.response?.status;
      if (status !== 404) {
        Logger.warn(
          `Could not stop EVAM pipeline ${pipelineId}: ${(error as Error)?.message}`,
          EvamService.name,
        );
      }
    }
  }

  private stopStatePipelines(stateId: string) {
    this.starting.delete(stateId);
    for (const [pipelineId, progress] of this.inProgress.entries()) {
      if (progress.stateId === stateId) {
        this.untrack(pipelineId);
        void this.abortPipeline(pipelineId);
      }
    }
  }

  @OnEvent(AppEvents.SUMMARY_REMOVED)
  summaryRemoved(stateId: string) {
    this.stopStatePipelines(stateId);
  }

  @OnEvent(PipelineEvents.CHUNKING_FAILED)
  chunkingFailed({ stateId }: ChunkingFailedEvent) {
    this.stopStatePipelines(stateId);
  }

  /** The start request is in flight: count it as in progress until it settles. */
  markStarting(stateId: string) {
    this.starting.add(stateId);
  }

  clearStarting(stateId: string) {
    this.starting.delete(stateId);
  }

  isChunkingInProgress(stateId: string): boolean {
    if (this.starting.has(stateId)) {
      return true;
    }

    for (const progress of this.inProgress.values()) {
      if (progress.stateId === stateId) {
        return true;
      }
    }

    return false;
  }

  addStateToProgress(stateId: string, pipelineId: string) {
    this.starting.delete(stateId);
    this.inProgress.set(pipelineId, { stateId, pipelineId });
  }

  getInferenceConfig(): ModelInfo {
    const model = this.$config.get<string>('evam.model')!;
    const device = this.$config.get<string>('evam.device')!;
    return { model, device };
  }

  availablePipelines(): EvamPipelineOption[] {
    const res: EvamPipelineOption[] = [];

    res.push({
      name: 'Ingestion with Object Detection',
      description:
        'While chunking the video pipeline also processes for object detection',
      value: EVAMPipelines.OBJECT_DETECTION,
    });
    res.push({
      name: 'Simple ingestion',
      description: 'Plain and simple video injestion',
      value: EVAMPipelines.BASIC_INGESTION,
    });

    return res;
  }

  startChunkingStub(
    identifier: string,
    location: string,
    userInputs: SummaryPipelineSampling,
    pipeline: string,
  ) {
    const evamApi = `http://${this.host}:${this.pipelinePort}/pipelines/user_defined_pipelines/${pipeline}`;

    const modelPath = this.$config.get<string>('evam.modelPath')!;
    const device = this.$config.get<string>('evam.device')!;

    const data: ChunkingRequestDTO = {
      source: {
        element: 'curlhttpsrc',
        type: 'gst',
        properties: {
          location,
        },
      },
      parameters: {
        'detection-properties': {
          model: modelPath,
          device,
        },
        publish: {
          minio_bucket: this.$config.get('datastore.bucketName')!,
          video_identifier: identifier,
          topic: this.videoTopic,
        },
        frame: userInputs.samplingFrame,
        chunk_duration: userInputs.chunkDuration,
        frame_width: userInputs.frameWidth ?? FRAME_WIDTH_DEFAULT,
      },
    };

    console.log('EVAM URL', evamApi);
    console.log('EVAM DATA', data);

    return this.$http.post<string>(evamApi, data, {
      headers: { 'Content-Type': 'application/json' },
    });
  }
}
