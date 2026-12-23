// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Injectable, Logger } from '@nestjs/common';
import {
  ModelInfo,
  State,
  StateActionStatus,
  StateChunk,
  StateChunkFrame,
} from '../models/state.model';
import { v4 as uuidV4 } from 'uuid';
import { EventEmitter2 } from '@nestjs/event-emitter';
import { SocketEvent } from 'src/events/socket.events';
import { SystemConfig } from 'src/video-upload/models/upload.model';
import { ChunkQueue } from 'src/evam/models/message-broker.model';
import { ConfigService } from '@nestjs/config';
import { StateDbService } from './state-db.service';
import {
  AudioTranscriptDTO,
  AudioTranscriptsParsed,
} from 'src/audio/models/audio.model';
import { Video } from 'src/video-upload/models/video.model';
import { SummaryPipelineSampling } from 'src/summary/models/summary-pipeline.model';
import { PipelineEvents } from 'src/events/Pipeline.events';
import { VideoEntity } from 'src/video-upload/models/video.entity';
import { AppEvents } from 'src/events/app.events';

const PERSIST_DELAY_MS = 3_000;

@Injectable()
export class StateService {
  private states: Map<string, State> = new Map();

  // Throttled DB writes so a restart can resume in-flight work. At most one
  // pending write per state; it saves whatever the state looks like then.
  private persistTimers = new Map<string, NodeJS.Timeout>();

  // Position in the ingestion queue (1 = next). Transient: rebuilt on restart.
  private queuePositions = new Map<string, number>();

  private loaded = false;

  constructor(
    private emitter: EventEmitter2,
    private $config: ConfigService,
    private $stateDb: StateDbService,
  ) {}

  async init(videos: VideoEntity[]) {
    const states = await this.$stateDb.getAllStates();
    states.forEach((state) => {
      const video = videos.find((v) => v.videoId === state.videoId);

      if (video) {
        const loadedState: State = {
          ...state,
          video: video,
          status: {
            ...state.status,
            videoChunking:
              (state.status as any).videoChunking ?? state.status.chunking,
          },
        };
        this.states.set(state.stateId, loadedState);
      }
    });
    this.loaded = true;
    console.log('StateService initialized with', this.states.size, 'states');
  }

  isLoaded() {
    return this.loaded;
  }

  fetchAll(): State[] {
    return Array.from(this.states.values());
  }

  /** Schedules a DB write for the state unless one is already pending. */
  persistSoon(stateId: string) {
    if (!this.states.has(stateId) || this.persistTimers.has(stateId)) {
      return;
    }
    const timer = setTimeout(() => {
      this.persistTimers.delete(stateId);
      void this.saveToDB(stateId);
    }, PERSIST_DELAY_MS);
    timer.unref?.();
    this.persistTimers.set(stateId, timer);
  }

  private clearPersistTimer(stateId: string) {
    const timer = this.persistTimers.get(stateId);
    if (timer) {
      clearTimeout(timer);
      this.persistTimers.delete(stateId);
    }
  }

  async saveToDB(stateId: string) {
    this.clearPersistTimer(stateId);
    if (this.states.has(stateId)) {
      const state = this.states.get(stateId);
      if (state) {
        try {
          const res = await this.$stateDb.updateState(stateId, state);
          Logger.log('State saved to DB:', res);
        } catch (error) {
          Logger.error('Error saving state to DB:', error);
        }
      }
    }
  }

  exists(stateId: string) {
    return this.states.has(stateId);
  }

  fetch(stateId: string): State | undefined {
    return this.states.get(stateId);
  }

  fetchChunk(stateId: string, chunkId: string): StateChunk | null {
    if (this.states.has(stateId)) {
      return this.states.get(stateId)!.chunks[chunkId] ?? null;
    }
    return null;
  }

  fetchFrame(stateId: string, frameId: string): StateChunkFrame | null {
    return this.states.get(stateId)?.frames[frameId] ?? null;
  }

  has(stateId: string): boolean {
    return this.states.has(stateId);
  }

  update(state: State) {
    this.states.set(state.stateId, state);
    this.syncSocket(state.stateId);
  }

  audioTrigger(stateId: string, audioRequest: AudioTranscriptDTO) {
    if (this.states.has(stateId)) {
      this.states.get(stateId)!.audio = {
        device: audioRequest.device,
        model: audioRequest.model_name,
        status: StateActionStatus.IN_PROGRESS,
        transcript: [],
        transcriptSummary: '',
        transcriptSummaryStatus: StateActionStatus.NA,
      };
    }
  }

  audioComplete(stateId: string, audioResult: AudioTranscriptsParsed) {
    if (this.states.has(stateId)) {
      this.states.get(stateId)!.audio!.status = StateActionStatus.COMPLETE;
      this.states.get(stateId)!.audio!.transcriptPath =
        audioResult.transcriptPath;
      this.states.get(stateId)!.audio!.transcript = audioResult.transcripts;
      this.syncSocket(stateId);
      // Transcripts are attached to chunks, so refresh chunks for every viewer.
      this.emitter.emit(SocketEvent.CHUNKING_DATA, { stateId });
    }
  }

  audioError(stateId: string) {
    if (this.states.has(stateId) && this.states.get(stateId)!.audio) {
      this.states.get(stateId)!.audio!.status = StateActionStatus.NA;
      this.states.get(stateId)!.audio!.transcriptSummaryStatus =
        StateActionStatus.NA;
      this.syncSocket(stateId);
    }
  }

  audioTranscriptSummaryProcessing(stateId: string) {
    if (this.states.has(stateId) && this.states.get(stateId)!.audio) {
      this.states.get(stateId)!.audio!.transcriptSummaryStatus =
        StateActionStatus.IN_PROGRESS;
      this.syncSocket(stateId);
    }
  }

  audioTranscriptSummaryError(stateId: string) {
    if (this.states.has(stateId) && this.states.get(stateId)!.audio) {
      this.states.get(stateId)!.audio!.transcriptSummaryStatus =
        StateActionStatus.ERROR;
      this.syncSocket(stateId);
    }
  }

  audioTranscriptSummaryComplete(stateId: string, summary: string) {
    if (this.states.has(stateId) && this.states.get(stateId)!.audio) {
      this.states.get(stateId)!.audio!.transcriptSummary = summary;
      this.states.get(stateId)!.audio!.transcriptSummaryStatus =
        StateActionStatus.COMPLETE;
      this.syncSocket(stateId);
    }
  }

  addChunk(stateId: string, chunk: ChunkQueue) {
    if (this.states.has(stateId)) {
      const createdAt: string = new Date().toISOString();
      const chunkId = chunk.chunkId.toString();
      const stateChunk: StateChunk = {
        chunkId,
      };

      const frames = chunk.frames.reduce(
        (acc: Record<string, StateChunkFrame>, frame) => {
          const frameId: string = frame.frameId.toString();
          acc[frameId] = {
            createdAt,
            frameId,
            chunkId,
            frameUri: frame.imageUri,
          };

          if (frame.metadata) {
            acc[frameId].metadata = frame.metadata;
          }

          return acc;
        },
        {},
      );

      const currentFrames = this.states.get(stateId)!.frames ?? {};

      this.states.get(stateId)!.chunks[stateChunk.chunkId] = stateChunk;
      this.states.get(stateId)!.frames = { ...currentFrames, ...frames };
      this.syncSocket(stateId);
      this.emitter.emit(SocketEvent.CHUNKING_DATA, { stateId, chunkId });
      this.emitter.emit(PipelineEvents.FRAMES_ADDED, stateId);
    }
  }

  updateEVAM(stateId: string, evamProcessId: string) {
    if (this.states.has(stateId)) {
      this.states.get(stateId)!.evamProcessId = evamProcessId;
      this.syncSocket(stateId);
    }
  }

  updateDataStoreUploadStatus(stateId: string, status: StateActionStatus) {
    if (this.states.has(stateId)) {
      this.states.get(stateId)!.status.dataStoreUpload = status;
      this.states.get(stateId)!.updatedAt = new Date().toISOString();
      this.syncSocket(stateId);
    }
  }

  private statusSync(stateId: string) {
    this.emitter.emit(SocketEvent.STATUS_SYNC, { stateId });
    this.persistSoon(stateId);
  }

  getQueuePosition(stateId: string): number | undefined {
    return this.queuePositions.get(stateId);
  }

  setQueuePosition(stateId: string, position: number | null) {
    const current = this.queuePositions.get(stateId);
    if (position === null) {
      this.queuePositions.delete(stateId);
    } else {
      this.queuePositions.set(stateId, position);
    }
    if ((position ?? undefined) !== current && this.states.has(stateId)) {
      this.emitter.emit(SocketEvent.STATUS_SYNC, { stateId });
    }
  }

  markIngestionQueued(stateId: string) {
    const state = this.states.get(stateId);
    if (state) {
      state.status.chunking = StateActionStatus.QUEUED;
      state.status.videoChunking = StateActionStatus.QUEUED;
      this.statusSync(stateId);
    }
  }

  /** Ingestion failed: nothing downstream can complete for this state. */
  markIngestionFailed(stateId: string, reason: string) {
    const state = this.states.get(stateId);
    if (state) {
      state.status.chunking = StateActionStatus.ERROR;
      if (state.status.videoChunking !== StateActionStatus.COMPLETE) {
        state.status.videoChunking = StateActionStatus.ERROR;
      }
      if (state.status.summarizing !== StateActionStatus.COMPLETE) {
        state.status.summarizing = StateActionStatus.ERROR;
      }
      state.lastError = reason;
      this.queuePositions.delete(stateId);
      this.settleUnfinishedWork(stateId);
      this.statusSync(stateId);
      void this.saveToDB(stateId);
    }
  }

  /**
   * A failed request runs nothing further, so captions and audio work it left
   * waiting or running are marked NA. Otherwise they keep the summary looking
   * active. Returns whether anything changed.
   */
  settleUnfinishedWork(stateId: string): boolean {
    const state = this.states.get(stateId);
    if (!state) {
      return false;
    }
    const unfinished = (status?: StateActionStatus) =>
      status === StateActionStatus.READY ||
      status === StateActionStatus.QUEUED ||
      status === StateActionStatus.IN_PROGRESS;

    let changed = false;
    for (const [frameKey, frameSummary] of Object.entries(
      state.frameSummaries ?? {},
    )) {
      if (unfinished(frameSummary.status)) {
        state.frameSummaries[frameKey] = {
          ...frameSummary,
          status: StateActionStatus.NA,
        };
        this.frameSummarySync(stateId, frameKey);
        changed = true;
      }
    }
    if (state.audio) {
      if (unfinished(state.audio.status)) {
        state.audio.status = StateActionStatus.NA;
        changed = true;
      }
      if (unfinished(state.audio.transcriptSummaryStatus)) {
        state.audio.transcriptSummaryStatus = StateActionStatus.NA;
        state.audio.transcriptSummary = '';
        changed = true;
      }
    }
    if (changed) {
      this.syncSocket(stateId);
    }
    return changed;
  }

  setSummaryError(stateId: string, reason: string) {
    const state = this.states.get(stateId);
    if (state) {
      state.status.summarizing = StateActionStatus.ERROR;
      state.lastError = reason;
      this.statusSync(stateId);
      void this.saveToDB(stateId);
    }
  }

  /** Clears partial summary text before a (re)try streams a new one. */
  resetSummary(stateId: string) {
    const state = this.states.get(stateId);
    if (state && state.summary) {
      state.summary = '';
      this.emitter.emit(SocketEvent.SUMMARY_SYNC, { stateId, summary: '' });
    }
  }

  /** Drops ingestion output so an interrupted state can ingest from scratch. */
  resetForReingest(stateId: string) {
    const state = this.states.get(stateId);
    if (state) {
      state.chunks = {};
      state.frames = {};
      state.frameSummaries = {};
      state.audio = undefined;
      state.summary = '';
      state.evamProcessId = undefined;
      state.lastError = null;
      state.status.chunking = StateActionStatus.NA;
      state.status.videoChunking = StateActionStatus.NA;
      state.status.summarizing = StateActionStatus.NA;
      this.syncSocket(stateId);
    }
  }

  /** Returns work that was running when the process stopped to the queue. */
  resetInterruptedWork(stateId: string) {
    const state = this.states.get(stateId);
    if (!state) {
      return;
    }
    for (const frameSummary of Object.values(state.frameSummaries)) {
      if (frameSummary.status === StateActionStatus.IN_PROGRESS) {
        frameSummary.status = StateActionStatus.READY;
        frameSummary.summary = '';
      }
    }
    if (
      state.status.summarizing === StateActionStatus.IN_PROGRESS ||
      state.status.summarizing === StateActionStatus.READY
    ) {
      state.status.summarizing = StateActionStatus.NA;
      state.summary = '';
    }
    if (
      state.audio?.transcriptSummaryStatus === StateActionStatus.IN_PROGRESS
    ) {
      state.audio.transcriptSummaryStatus = StateActionStatus.NA;
      state.audio.transcriptSummary = '';
    }
    this.syncSocket(stateId);
  }

  updateSummaryStatus(stateId: string, status: StateActionStatus) {
    if (this.states.has(stateId)) {
      this.states.get(stateId)!.status.summarizing = status;

      this.statusSync(stateId);
    }
  }

  addSummaryStream(stateId: string, summaryChunk: string) {
    if (this.states.has(stateId)) {
      this.states.get(stateId)!.summary =
        (this.states.get(stateId)!.summary ?? '') + summaryChunk;
    }
  }

  summaryComplete(stateId: string, summary: string) {
    if (this.states.has(stateId)) {
      this.states.get(stateId)!.summary = summary;
      this.updateSummaryStatus(stateId, StateActionStatus.COMPLETE);
      this.saveToDB(stateId);
      this.emitter.emit(SocketEvent.SUMMARY_SYNC, { stateId, summary });
    }
  }

  updateChunkingStatus(stateId: string, status: StateActionStatus) {
    if (this.states.has(stateId)) {
      this.states.get(stateId)!.status.chunking = status;
      this.statusSync(stateId);
    }
  }

  updateVideoChunkingStatus(stateId: string, status: StateActionStatus) {
    if (this.states.has(stateId)) {
      this.states.get(stateId)!.status.videoChunking = status;
      this.statusSync(stateId);
    }
  }

  private frameSummarySync(stateId: string, frameKey: string) {
    this.emitter.emit(SocketEvent.FRAME_SUMMARY_SYNC, { stateId, frameKey });
    this.persistSoon(stateId);
  }

  addFrameSummary(stateId: string, frameIds: string[], summary: string = '') {
    if (this.states.has(stateId)) {
      const frameIdsNum: number[] = frameIds.map((el) => +el);

      const startFrame = Math.min(...frameIdsNum).toString();
      const endFrame = Math.max(...frameIdsNum).toString();
      const frameKey = frameIds.join('#');

      const frameData = {
        endFrame,
        startFrame,
        frameKey,
        frames: frameIds,
        status: StateActionStatus.READY,
        summary,
      };

      if (this.states.get(stateId)!.frameSummaries[frameKey]) {
        return;
      }

      this.states.get(stateId)!.frameSummaries[frameKey] = frameData;
      this.frameSummarySync(stateId, frameKey);
    }
  }

  updateFrameSummary(
    stateId: string,
    frameKey: string,
    status: StateActionStatus,
    summary: string = '',
  ) {
    if (this.states.has(stateId)) {
      if (this.states.get(stateId)!.frameSummaries[frameKey]) {
        this.states.get(stateId)!.frameSummaries[frameKey] = {
          ...this.states.get(stateId)!.frameSummaries[frameKey],
          status,
          summary,
        };
        this.frameSummarySync(stateId, frameKey);
      }
    }
  }

  private configSync(stateId: string) {
    this.emitter.emit(SocketEvent.CONFIG_SYNC, stateId);
  }

  addEVAMInferenceConfig(stateId: string, modelInfo: ModelInfo) {
    if (this.states.has(stateId)) {
      if (!this.states.get(stateId)!.inferenceConfig!.objectDetection) {
        this.states.get(stateId)!.inferenceConfig!.objectDetection = modelInfo;
        this.configSync(stateId);
      }
    }
  }
  addTextInferenceConfig(stateId: string, modelInfo: ModelInfo) {
    if (this.states.has(stateId)) {
      if (!this.states.get(stateId)!.inferenceConfig!.textInference) {
        this.states.get(stateId)!.inferenceConfig!.textInference = modelInfo;
        this.configSync(stateId);
      }
    }
  }
  addImageInferenceConfig(stateId: string, modelInfo: ModelInfo) {
    if (this.states.has(stateId)) {
      if (!this.states.get(stateId)!.inferenceConfig!.imageInference) {
        this.states.get(stateId)!.inferenceConfig!.imageInference = modelInfo;
        this.configSync(stateId);
      }
    }
  }

  searchEmbeddingsCreated(stateId: string, frameKey: string) {
    if (this.states.has(stateId)) {
      if (this.states.get(stateId)!.frameSummaries[frameKey]) {
        this.states.get(stateId)!.frameSummaries[frameKey].embeddingsCreated =
          true;
      }
    }
  }

  async create(
    videoData: Video,
    title: string,
    systemConfig: SystemConfig,
    samplingInputs: SummaryPipelineSampling,
  ) {
    const stateId = uuidV4();
    const state: State = {
      createdAt: new Date().toISOString(),
      updatedAt: new Date().toISOString(),
      stateId,
      title,
      video: videoData,
      systemConfig,
      userInputs: samplingInputs,
      chunks: {},
      frames: {},
      frameSummaries: {},
      inferenceConfig: {},
      status: {
        summarizing: StateActionStatus.NA,
        dataStoreUpload: StateActionStatus.NA,
        // Saved as queued (not NA) so restart recovery can tell states
        // created by this scheduler from older rows it must leave alone.
        chunking: StateActionStatus.QUEUED,
        videoChunking: StateActionStatus.QUEUED,
      },
    };

    const { video, ...stateWithoutVideo } = state;

    await this.$stateDb.addState({
      ...stateWithoutVideo,
      videoId: video.videoId,
    });

    this.update(state);

    this.emitter.emit(PipelineEvents.SUMMARY_PIPELINE_START, stateId);

    return state;
  }

  async remove(stateId: string) {
    if (this.states.has(stateId)) {
      this.clearPersistTimer(stateId);
      await this.$stateDb.removeState(stateId);
      this.states.delete(stateId);
      this.queuePositions.delete(stateId);
      this.emitter.emit(AppEvents.SUMMARY_REMOVED, stateId);
    }
  }

  syncSocket(stateId: string) {
    if (this.states.has(stateId)) {
      this.emitter.emit(SocketEvent.STATE_SYNC, { stateId });
      this.persistSoon(stateId);
    }
  }
}
