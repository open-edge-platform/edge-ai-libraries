// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Injectable } from '@nestjs/common';
import {
  CountStatus,
  UIChunk,
  UIFrame,
  UIState,
  UIStateStatus,
} from '../models/uiState.model';
import { StateService } from './state.service';
import {
  FrameSummary,
  InferenceConfig,
  State,
  StateActionStatus,
  StateAudio,
} from '../models/state.model';

function countFrameSummaryStatus(state: State): CountStatus {
  const counts = Object.fromEntries(
    Object.values(StateActionStatus).map((status) => [status, 0]),
  ) as CountStatus;
  for (const frameSummary of Object.values(state.frameSummaries)) {
    counts[frameSummary.status] = (counts[frameSummary.status] ?? 0) + 1;
  }
  return counts;
}

@Injectable()
export class UiService {
  constructor(private $state: StateService) {}

  getInferenceConfig(stateId: string, state?: State): InferenceConfig {
    if (!state) {
      state = this.$state.fetch(stateId);
    }

    let inferenceConfig: InferenceConfig = {};

    if (state) {
      inferenceConfig = { ...(state.inferenceConfig ?? {}) };
    }

    return inferenceConfig;
  }

  getSummaryData(stateId: string, frameKey: string): FrameSummary | null {
    const state = this.$state.fetch(stateId);
    return state?.frameSummaries[frameKey] ?? null;
  }

  getStateStatus(stateId: string, state?: State): UIStateStatus | null {
    if (!state) {
      state = this.$state.fetch(stateId);
    }

    if (state) {
      const statusData: UIStateStatus = {
        chunkingStatus: state.status.chunking,
        videoChunkingStatus: state.status.videoChunking,
        frameSummaryStatus: countFrameSummaryStatus(state),
        videoSummaryStatus: state.status.summarizing,
        audioStatus: state.audio?.status,
        audioTranscriptSummaryStatus: state.audio?.transcriptSummaryStatus,
        queuePosition: this.$state.getQueuePosition(stateId) ?? null,
        lastError: state.lastError ?? null,
      };

      return statusData;
    }

    return null;
  }

  getUIChunks(stateId: string, state?: State): UIChunk[] {
    if (!state) {
      state = this.$state.fetch(stateId);
    }

    if (state) {
      const uiChunks = Object.values(state.chunks)
        .map((chunk) => this.getUiChunk(stateId, chunk.chunkId, state)!)
        .sort((a, b) => +a.chunkId - +b.chunkId);

      if (uiChunks.length > 0) {
        uiChunks[uiChunks.length - 1].duration.to = -1;
      }

      return uiChunks;
    }

    return [];
  }

  getUiChunk(stateId: string, chunkId: string, state?: State): UIChunk | null {
    if (!state) {
      state = this.$state.fetch(stateId);
    }

    if (state) {
      const chunk = state.chunks[chunkId];

      const userInputs = state.userInputs;

      if (chunk) {
        const chunkFrom = (+chunkId - 1) * userInputs.chunkDuration;
        const chunkTo = chunkFrom + userInputs.chunkDuration;

        const uiChunk: UIChunk = {
          chunkId,
          duration: {
            from: chunkFrom,
            to: chunkTo,
          },
        };

        if (state.audio && state.audio.transcript.length > 0) {
          const transcripts = state.audio.transcript
            .filter(
              (el) =>
                (el.startSeconds >= chunkFrom && el.startSeconds <= chunkTo) ||
                (el.endSeconds >= chunkFrom && el.endSeconds <= chunkTo),
            )
            .map((el) =>
              [el.id, `${el.startTime} --> ${el.endTime}`, el.text].join('\n'),
            )
            .join('\n\n');

          if (transcripts) {
            uiChunk.audioTranscripts = transcripts;
          }
        }

        return uiChunk;
      }
    }

    return null;
  }

  getAudioSettings(stateId: string, state?: State): StateAudio | null {
    if (!state) {
      state = this.$state.fetch(stateId);
    }
    if (state && state.audio) {
      const audioSettings: StateAudio = {
        device: state.audio.device,
        model: state.audio.model,
        status: state.audio.status,
        transcript: [],
      };
      if (state.audio.transcriptPath) {
        audioSettings.transcriptPath = state.audio.transcriptPath;
      }
      return audioSettings;
    }

    return null;
  }

  getUIFrames(stateId: string, state?: State): UIFrame[] {
    if (!state) {
      state = this.$state.fetch(stateId);
    }

    if (state) {
      return Object.values(state.frames)
        .map((frame) => this.getUiFrame(stateId, frame.frameId, state)!)
        .sort((a, b) => +a.frameId - +b.frameId);
    }

    return [];
  }

  getUiFrame(stateId: string, frameId: string, state?: State): UIFrame | null {
    if (!state) {
      state = this.$state.fetch(stateId);
    }

    if (state && state.frames[frameId]) {
      const frame = state.frames[frameId];

      const uiFrame: UIFrame = {
        chunkId: frame.chunkId,
        frameId: frame.frameId,
        url: frame.frameUri,
        videoTimeStamp: frame.metadata?.frame_timestamp ?? 0,
      };

      return uiFrame;
    }

    return null;
  }

  getUiState(stateId: string): UIState | null {
    const state = this.$state.fetch(stateId);

    if (state) {
      const uiState: UIState = {
        chunks: [],
        frames: [],
        stateId: state.stateId,
        createdAt: state.createdAt,
        title: state.title,
        userInputs: state.userInputs,
        frameSummaries: Object.values(state.frameSummaries).map((curr) => ({
          ...curr,
          stateId,
        })),
        videoId: state.video.videoId,
        summary: state.summary ?? '',
        systemConfig: state.systemConfig,
        chunkingStatus: state.status.chunking,
        videoChunkingStatus: state.status.videoChunking,
        inferenceConfig: this.getInferenceConfig(stateId, state),
        frameSummaryStatus: countFrameSummaryStatus(state),
        videoSummaryStatus: state.status.summarizing,
        audioStatus: state.audio?.status,
        audioTranscriptSummaryStatus: state.audio?.transcriptSummaryStatus,
        audioTranscriptSummary: state.audio?.transcriptSummary,
        queuePosition: this.$state.getQueuePosition(stateId) ?? null,
        lastError: state.lastError ?? null,
      };

      if (state.userInputs) {
        uiState.userInputs = state.userInputs;
      }

      if (state.video) {
        uiState.videoId = state.video.videoId;
      }

      uiState.chunks = this.getUIChunks(stateId, state);
      uiState.frames = this.getUIFrames(stateId, state);

      return uiState;
    }

    return null;
  }
}
