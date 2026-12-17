// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { createAsyncThunk, createSelector, createSlice, PayloadAction } from '@reduxjs/toolkit';
import {
  ICDTO,
  StateStatus,
  SummaryState,
  SummaryStreamChunk,
  UIState,
  UIStatusForState,
  UISummaryState,
} from './summary';
import { RootState } from '../store';
import axios from 'axios';
import { APP_URL } from '../../config';

/**
 * Newest first. Summaries without a start time (older backends) go last, in a
 * stable order, so the list doesn't reshuffle between loads.
 */
export const compareSummaries = (a: UISummaryState, b: UISummaryState): number => {
  const at = a.createdAt ? Date.parse(a.createdAt) : NaN;
  const bt = b.createdAt ? Date.parse(b.createdAt) : NaN;
  if (!Number.isNaN(at) || !Number.isNaN(bt)) {
    if (Number.isNaN(at)) return 1;
    if (Number.isNaN(bt)) return -1;
    if (at !== bt) return bt - at;
  }
  return String(a.stateId ?? '').localeCompare(String(b.stateId ?? ''));
};

const orderedIds = (summaries: Record<string, UISummaryState>): string[] =>
  Object.values(summaries)
    .sort(compareSummaries)
    .map((summary) => summary.stateId);

/** The summary that takes the removed one's place in the list, else the one before it. */
const neighbourOf = (order: string[], removedId: string, remaining: Record<string, UISummaryState>): string | null => {
  const index = order.indexOf(removedId);
  const after = order.slice(index + 1).find((id) => remaining[id]);
  if (after) return after;
  const before = order
    .slice(0, Math.max(index, 0))
    .reverse()
    .find((id) => remaining[id]);
  return before ?? null;
};

const initialState: SummaryState = {
  summaries: {},
  selectedSummary: null,
  status: StateStatus.IDLE,
};

export const SummarySlice = createSlice({
  name: 'summary',
  initialState,
  reducers: {
    addSummary: (state: SummaryState, action: PayloadAction<UIState>) => {
      const {
        stateId,
        createdAt,
        userInputs,
        chunkingStatus,
        videoChunkingStatus,
        chunks,
        frames,
        summary,
        videoSummaryStatus,
        frameSummaries,
        frameSummaryStatus,
        systemConfig,
        inferenceConfig,
        videoId,
        title,
        audioTranscriptSummary,
        audioStatus,
        audioTranscriptSummaryStatus,
        queuePosition,
        lastError,
      } = action.payload;

      const summaryState: UISummaryState = {
        stateId,
        createdAt,
        summary,
        userInputs,
        title,
        chunkingStatus,
        videoChunkingStatus,
        inferenceConfig,
        chunksCount: chunks.length,
        framesCount: frames.length,
        frameSummaries: frameSummaries.length,
        videoId,
        frameSummaryStatus,
        videoSummaryStatus,
        systemConfig,
        audioTranscriptSummary,
        audioStatus,
        audioTranscriptSummaryStatus,
        queuePosition,
        lastError,
      };

      state.summaries[stateId] = summaryState;

      // state.summaries[stateId] = { stateId, data: action.payload };
    },

    updateSummaryData: (state: SummaryState, action: PayloadAction<UIState>) => {
      const {
        stateId,
        createdAt,
        chunkingStatus,
        videoChunkingStatus,
        chunks,
        frames,
        summary,
        userInputs,
        videoSummaryStatus,
        inferenceConfig,
        videoId,
        frameSummaries,
        frameSummaryStatus,
        systemConfig,
        title,
        audioTranscriptSummary,
        audioStatus,
        audioTranscriptSummaryStatus,
        queuePosition,
        lastError,
      } = action.payload;

      const summaryState: UISummaryState = {
        stateId,
        createdAt: createdAt ?? state.summaries[stateId]?.createdAt,
        summary,
        userInputs,
        chunkingStatus,
        videoChunkingStatus,
        videoSummaryStatus,
        inferenceConfig,
        chunksCount: chunks.length,
        framesCount: frames.length,
        videoId,
        frameSummaries: frameSummaries.length,
        frameSummaryStatus,
        systemConfig,
        title,
        audioTranscriptSummary,
        audioStatus,
        audioTranscriptSummaryStatus,
        queuePosition,
        lastError,
      };

      state.summaries[stateId] = summaryState;
    },

    selectSummary: (state: SummaryState, action: PayloadAction<string>) => {
      state.selectedSummary = action.payload;
    },

    updateInferenceConfig: (state: SummaryState, action: PayloadAction<ICDTO>) => {
      const { stateId, ...iConfig } = action.payload;

      if (state.summaries[stateId]) {
        state.summaries[stateId].inferenceConfig = iConfig;
      }
    },

    updateSummaryStatus: (state: SummaryState, action: PayloadAction<UIStatusForState>) => {
      const { stateId, ...statuses } = action.payload;

      if (state.summaries[stateId]) {
        state.summaries[stateId] = { ...state.summaries[stateId], ...statuses };
      }
    },

    /** Drops summaries of a deleted video; the server already removed them. */
    removeSummariesForVideo: (state: SummaryState, action: PayloadAction<string>) => {
      const videoId = action.payload;
      const order = orderedIds(state.summaries);
      for (const [stateId, summary] of Object.entries(state.summaries)) {
        if (summary.videoId === videoId) {
          delete state.summaries[stateId];
        }
      }
      if (state.selectedSummary && !state.summaries[state.selectedSummary]) {
        state.selectedSummary = neighbourOf(order, state.selectedSummary, state.summaries);
      }
    },

    updateSummaryChunk: (state: SummaryState, action: PayloadAction<SummaryStreamChunk>) => {
      const { stateId, streamChunk } = action.payload;

      if (state.summaries[stateId]) {
        state.summaries[stateId].summary = streamChunk;
      }
    },
  },
  extraReducers: (builder) => {
    builder.addCase(SummaryRemove.fulfilled, (state, action) => {
      state.status = StateStatus.IDLE;
      const { stateId } = action.payload;
      const order = orderedIds(state.summaries);

      if (state.summaries[stateId]) {
        delete state.summaries[stateId];
      }

      // Deleting the open summary opens its neighbour; deleting another keeps the current one.
      if (state.selectedSummary === stateId) {
        state.selectedSummary = neighbourOf(order, stateId, state.summaries);
      }
    });
    builder.addCase(SummaryTitlesRefresh.fulfilled, (state, action) => {
      for (const fresh of action.payload) {
        const known = state.summaries[fresh.stateId];
        if (known) {
          known.title = fresh.title;
          known.createdAt = fresh.createdAt ?? known.createdAt;
        }
      }
    });
    builder.addCase(SummaryLoad.pending, (state) => {
      state.summaries = {};
      state.selectedSummary = null;
      state.status = StateStatus.LOADING;
    });
    builder.addCase(SummaryLoad.fulfilled, (state, action) => {
      state.status = StateStatus.IDLE;
      state.summaries = action.payload.reduce(
        (acc, curr) => {
          acc[curr.stateId] = {
            ...curr,
            chunksCount: curr.chunks.length,
            framesCount: curr.frames.length,
            frameSummaries: curr.frameSummaries.length,
          };

          return acc;
        },
        {} as Record<string, UISummaryState>,
      );

      state.selectedSummary = orderedIds(state.summaries)[0] ?? null;
    });
  },
});

export const SummaryLoad = createAsyncThunk('summary/load', async () => {
  const res = await axios.get<UIState[]>(`${APP_URL}/summary/ui`);
  return res.data;
});

/** Re-reads titles without resetting the list, e.g. after a video rename renamed its summaries. */
export const SummaryTitlesRefresh = createAsyncThunk('summary/refreshTitles', async () => {
  const res = await axios.get<UIState[]>(`${APP_URL}/summary/ui`);
  return res.data;
});

export const SummaryRemove = createAsyncThunk('summary/remove', async (stateId: string) => {
  const res = await axios.delete<{ message: string }>(`${APP_URL}/summary/${stateId}`);

  return { status: res.status, stateId };
});

const selectSummaryState = (state: RootState) => state.summaries;

/** The open summary; the chunk and frame selectors read it too, so every panel shows the same summary. */
export const selectSelectedSummaryId = (state: RootState) => state.summaries.selectedSummary;

export const SummarySelector = createSelector([selectSummaryState], (summaryState) => ({
  summaries: summaryState.summaries ?? [],
  status: summaryState.status,

  getSystemConfig: summaryState.selectedSummary
    ? (summaryState.summaries[summaryState.selectedSummary]?.systemConfig ?? null)
    : null,

  getChunkCount: summaryState.selectedSummary
    ? (summaryState.summaries[summaryState.selectedSummary]?.chunksCount ?? 0)
    : 0,
  getFrameCount: summaryState.selectedSummary
    ? (summaryState.summaries[summaryState.selectedSummary]?.framesCount ?? 0)
    : 0,

  selectedSummaryId: summaryState.selectedSummary,
  selectedSummary: summaryState.selectedSummary ? (summaryState.summaries[summaryState.selectedSummary] ?? null) : null,
  sidebarSummaries: Object.values(summaryState.summaries)
    .sort(compareSummaries)
    .map((summary) => ({
      selected: summaryState.selectedSummary == summary.stateId,
      ...summary,
    })),
  summaryIds: Object.keys(summaryState.summaries),
}));

export const SummaryActions = SummarySlice.actions;
export const SummaryReducers = SummarySlice.reducer;
