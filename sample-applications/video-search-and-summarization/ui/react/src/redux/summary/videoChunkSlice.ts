// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { createSelector, createSlice, PayloadAction } from '@reduxjs/toolkit';
import { UIChunk, UIChunkForState, UIState, VideoChunkState } from './summary';
import { RootState } from '../store';
import { SummaryLoad } from './summarySlice';

const initialState: VideoChunkState = {
  chunks: {},
  selectedSummary: null,
};

export const VideoChunkSlice = createSlice({
  name: 'chunks',
  initialState,
  reducers: {
    setSelectedSummary: (state: VideoChunkState, action: PayloadAction<string>) => {
      state.selectedSummary = action.payload;
    },
    reset: (state: VideoChunkState) => {
      state.chunks = {};
    },
    /**
     * Merges chunks without moving backwards: a refetch can land after a newer
     * socket update, so a known end time or transcript is never replaced by an
     * older "open" end (-1) or a missing transcript. Unchanged chunks keep their
     * object so updates for other summaries do not re-render this one.
     */
    addChunks: (state: VideoChunkState, action: PayloadAction<UIChunkForState[]>) => {
      for (const curr of action.payload) {
        const chunkKey: string = [curr.stateId, curr.chunkId].join('#');
        const prev = state.chunks[chunkKey];

        if (!prev) {
          state.chunks[chunkKey] = curr;
          continue;
        }

        const to = curr.duration.to === -1 && prev.duration.to !== -1 ? prev.duration.to : curr.duration.to;
        const audioTranscripts = curr.audioTranscripts ?? prev.audioTranscripts;

        if (prev.duration.from !== curr.duration.from || prev.duration.to !== to) {
          prev.duration = { from: curr.duration.from, to };
        }
        if (prev.audioTranscripts !== audioTranscripts) {
          prev.audioTranscripts = audioTranscripts;
        }
      }
    },
  },
  extraReducers: (builder) => {
    builder.addCase(SummaryLoad.pending, (state) => {
      state.chunks = {};
      state.selectedSummary = null;
    });
    builder.addCase(SummaryLoad.fulfilled, (state, action: PayloadAction<UIState[]>) => {
      let chunks: Record<string, UIChunkForState> = {};

      if (action.payload.length > 0) {
        state.selectedSummary = action.payload[0].stateId;
      }

      for (const state of action.payload) {
        const stateId = state.stateId;

        const stateChunks = state.chunks.reduce(
          (acc: Record<string, UIChunkForState>, curr: UIChunk) => {
            const chunkKey: string = [stateId, curr.chunkId].join('#');
            acc[chunkKey] = { ...curr, stateId };
            return acc;
          },
          {} as Record<string, UIChunkForState>,
        );

        chunks = { ...chunks, ...stateChunks };
      }

      state.chunks = chunks;
    });
  },
});

export const VideoChunksState = (root: RootState) => root.videoChunks;

export const VideoChunkActions = VideoChunkSlice.actions;
export const VideoChunkReducer = VideoChunkSlice.reducer;

export const VideoChunkSelector = createSelector([VideoChunksState], (videoChunkState) => ({
  chunkKeys: videoChunkState.selectedSummary
    ? Object.values(videoChunkState.chunks)
        .filter((el) => el.stateId === videoChunkState.selectedSummary)
        .map((el) => [el.stateId, el.chunkId].join('#'))
    : [],

  chunkData: videoChunkState.chunks ?? null,
}));
