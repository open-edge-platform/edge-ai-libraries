// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { createSelector, createSlice, PayloadAction } from '@reduxjs/toolkit';
import {
  ChunkSummaryStatusFromFrames,
  CountStatus,
  StateActionStatus,
  UIFrameForState,
  UIFrameSummary,
  UIState,
  VideoFrameState,
} from './summary';
import { RootState } from '../store';
import { SummaryLoad } from './summarySlice';

const initialState: VideoFrameState = {
  frames: {},
  frameSummaries: {},
  selectedSummary: null,
};

export const VideoFrameSlice = createSlice({
  name: 'VideoFrames',
  initialState,
  reducers: {
    /** Frames never change once extracted, so only unseen or altered ones are written. */
    addFrames: (state: VideoFrameState, action: PayloadAction<UIFrameForState[]>) => {
      for (const curr of action.payload) {
        const { stateId, chunkId, frameId } = curr;
        const frameKey = [stateId, chunkId, frameId].join('#');
        const prev = state.frames[frameKey];

        if (!prev || prev.url !== curr.url || prev.videoTimeStamp !== curr.videoTimeStamp) {
          state.frames[frameKey] = curr;
        }
      }
    },
    reset: (state: VideoFrameState) => {
      state.frames = {};
      state.frameSummaries = {};
      state.selectedSummary = null;
    },

    updateFrameSummary: (state: VideoFrameState, action: PayloadAction<UIFrameSummary>) => {
      const { stateId, frameKey } = action.payload;
      state.frameSummaries[[stateId, frameKey].join('#')] = action.payload;
    },

    selectSummary: (state: VideoFrameState, action: PayloadAction<string>) => {
      state.selectedSummary = action.payload;
    },
  },
  extraReducers: (builder) => {
    builder.addCase(SummaryLoad.pending, (state) => {
      state.frames = {};
      state.frameSummaries = {};
      state.selectedSummary = null;
    });
    builder.addCase(SummaryLoad.fulfilled, (state, action: PayloadAction<UIState[]>) => {
      let stateFrames = {};
      let stateFrameSummaries = {};

      if (action.payload.length > 0) {
        state.selectedSummary = action.payload[0].stateId;
      }

      for (const summary of action.payload) {
        const { stateId, frames } = summary;
        const frameData = frames.reduce((acc: Record<string, UIFrameForState>, curr) => {
          const { chunkId, frameId } = curr;
          const frameKey = [stateId, chunkId, frameId].join('#');
          acc[frameKey] = { ...curr, stateId };
          return acc;
        }, {});

        const frameSummaries = summary.frameSummaries.reduce(
          (acc: Record<string, UIFrameSummary>, curr) => {
            const { frameKey } = curr;
            acc[[stateId, frameKey].join('#')] = curr;
            return acc;
          },
          {} as Record<string, UIFrameSummary>,
        );

        stateFrameSummaries = { ...stateFrameSummaries, ...frameSummaries };
        stateFrames = { ...stateFrames, ...frameData };
      }

      state.frames = stateFrames;
      state.frameSummaries = stateFrameSummaries;
    });
  },
});

export const selectVideoFrame = (root: RootState) => root.videoFrames;

/** Summaries with a chunk caption that is queued or running, across every summary. */
export const selectCaptioningStateIds = createSelector(
  [(root: RootState) => root.videoFrames.frameSummaries],
  (frameSummaries): string[] => {
    const ids = new Set<string>();
    for (const frameSummary of Object.values(frameSummaries)) {
      if (frameSummary.status === StateActionStatus.READY || frameSummary.status === StateActionStatus.IN_PROGRESS) {
        ids.add(frameSummary.stateId);
      }
    }
    return [...ids].sort();
  },
);

export const VideoFramesAction = VideoFrameSlice.actions;
export const VideoFrameReducer = VideoFrameSlice.reducer;
export const VideoFrameSelector = createSelector([selectVideoFrame], (frameState: VideoFrameState) => ({
  frameKeys: (chunkId: string) =>
    frameState.selectedSummary
      ? Object.values(frameState.frames)
          .filter((el) => el.stateId == frameState.selectedSummary && el.chunkId == chunkId)
          .map((curr) => [curr.stateId, curr.chunkId, curr.frameId].join('#'))
      : [],
  frameSummaries: Object.values(frameState.frameSummaries)
    .filter((el) => el.stateId == frameState.selectedSummary)
    .sort((a, b) => +a.startFrame - +b.startFrame),

  frameSummaryStatusCount: Object.values(frameState.frameSummaries)
    .filter((el) => el.stateId == frameState.selectedSummary)
    .reduce(
      (acc: CountStatus, curr: UIFrameSummary) => {
        acc[curr.status] = (acc[curr.status] ?? 0) + 1;
        return acc;
      },
      { ready: 0, inProgress: 0, complete: 0, na: 0 },
    ),

  frameSummaryStatus: (chunkId: string) => {
    const response: ChunkSummaryStatusFromFrames = {
      summaryUsingFrames: 0,
      summaries: [],
      summaryStatus: StateActionStatus.NA,
      hasEmbeddings: false,
    };

    const frames = (
      frameState.selectedSummary ? Object.values(frameState.frames).filter((el) => el.chunkId === chunkId) : []
    ).sort((a, b) => +a.frameId - +b.frameId);

    if (frames.length > 0) {
      const firstFrame = frames[0];
      const lastFrame = frames[frames.length - 1];

      const relevantSumms = Object.values(frameState.frameSummaries).filter(
        (el) =>
          (+firstFrame.frameId >= +el.startFrame && +firstFrame <= +el.endFrame) ||
          (+lastFrame.frameId >= +el.startFrame && +lastFrame.frameId <= +el.endFrame),
      );

      for (const summ of relevantSumms) {
        if (summ.status !== StateActionStatus.COMPLETE) {
          response.summaryUsingFrames += 1;
        }

        if (summ.summary) {
          response.summaries.push({
            summary: summ.summary,
            status: summ.status,
            frames: summ.frames,
          });
        }
      }
    }

    console.log(response);

    return response;
  },

  frames: Object.values(frameState.frames)
    .filter((el) => el.stateId === frameState.selectedSummary)
    .sort((a, b) => +a.frameId - +b.frameId),
  frameData: (frameKey: string) => {
    return frameState.frames[frameKey] ?? null;
  },
}));
