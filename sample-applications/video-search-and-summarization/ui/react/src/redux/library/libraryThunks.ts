// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { createAsyncThunk } from '@reduxjs/toolkit';
import { SystemConfigWithMeta } from '../summary/summary';
import { SummaryActions } from '../summary/summarySlice';
import { LoadTags } from '../search/searchSlice';
import { Video } from '../video/video';
import { settingsApi } from '../settings/settingsApi';
import { BATCH_TERMINAL_STATES, defaultSummaryDTO, toApiError, videoApi } from '../video/videoApi';
import { videosLoad } from '../video/videoSlice';
import { LibraryActions } from './librarySlice';

export const SEARCH_POLL_INTERVAL_MS = 2000;

export interface BatchOutcome {
  succeeded: string[];
  failed: { videoId: string; message: string }[];
}

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Indexes existing videos for search in one batch job and follows it to the
 * end. The rows show as busy meanwhile.
 */
export const addVideosToSearch = createAsyncThunk<BatchOutcome, string[], { rejectValue: string }>(
  'library/addToSearch',
  async (videoIds, { dispatch, rejectWithValue }) => {
    dispatch(LibraryActions.markSearchPending(videoIds));
    try {
      const { job_id: jobId } = await videoApi.submitSearchBatch(videoIds);
      let status = await videoApi.searchBatchStatus(jobId);
      while (!BATCH_TERMINAL_STATES.includes(status.state)) {
        await wait(SEARCH_POLL_INTERVAL_MS);
        status = await videoApi.searchBatchStatus(jobId);
      }

      const failed = status.items
        .filter((item) => item.status !== 'success')
        .map((item) => ({
          videoId: item.video_id ?? item.identifier,
          message: item.message ?? item.status,
        }));
      const failedIds = new Set(failed.map((item) => item.videoId));
      return {
        succeeded: videoIds.filter((videoId) => !failedIds.has(videoId)),
        failed,
      };
    } catch (error) {
      return rejectWithValue(toApiError(error, 'Unable to add videos to search.').message);
    } finally {
      dispatch(LibraryActions.clearSearchPending(videoIds));
      dispatch(videosLoad());
      dispatch(LoadTags());
    }
  },
);

/** Starts a summary with the default settings for each video. */
export const summarizeWithDefaults = createAsyncThunk<BatchOutcome, Video[], { rejectValue: string }>(
  'library/summarizeDefaults',
  async (videos, { dispatch, rejectWithValue }) => {
    let config: SystemConfigWithMeta;
    try {
      config = await videoApi.systemConfig();
    } catch (error) {
      return rejectWithValue(toApiError(error, 'Unable to load the summary settings.').message);
    }
    // Saved defaults are optional: without them the deployment defaults apply.
    const settings = await settingsApi.get().then(
      (ro) => ro.values,
      () => undefined,
    );

    const outcome: BatchOutcome = { succeeded: [], failed: [] };
    for (const video of videos) {
      try {
        const { summaryPipelineId } = await videoApi.startSummary(defaultSummaryDTO(config, video, settings));
        const state = await videoApi.summaryState(summaryPipelineId);
        dispatch(SummaryActions.addSummary(state));
        outcome.succeeded.push(video.videoId);
      } catch (error) {
        outcome.failed.push({
          videoId: video.videoId,
          message: toApiError(error, 'Unable to start the summary.').message,
        });
      }
    }
    return outcome;
  },
);
