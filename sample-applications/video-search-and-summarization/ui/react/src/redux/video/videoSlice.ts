// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { createAsyncThunk, createSelector, createSlice, PayloadAction } from '@reduxjs/toolkit';
import { VideosRO, VideosState } from './video';
import { RootState } from '../store';
import axios from 'axios';
import { APP_URL, ASSETS_ENDPOINT } from '../../config';
import { StateActionStatus } from '../summary/summary';
import { resolveVideoUrl } from './videoUrl';
import { ApiError, toApiError, videoApi, VideoDeleteRO, VideoUpdatePayload, VideoUpdateRO } from './videoApi';

const initialState: VideosState = {
  videos: [],
  status: StateActionStatus.READY,
};

export const VideoSlice = createSlice({
  name: 'videos',
  initialState,
  reducers: {
    addVideo: (state: VideosState, action) => {
      state.videos.push(action.payload);
    },
    removeVideo: (state: VideosState, action) => {
      state.videos = state.videos.filter((video) => video.videoId !== action.payload.videoId);
    },
    updateVideo: (state: VideosState, action) => {
      const index = state.videos.findIndex((video) => video.videoId === action.payload.videoId);
      if (index !== -1) {
        state.videos[index] = { ...state.videos[index], ...action.payload };
      }
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(videosLoad.pending, (state) => {
        state.status = StateActionStatus.IN_PROGRESS;
      })
      .addCase(videosLoad.fulfilled, (state, action: PayloadAction<VideosRO>) => {
        state.status = StateActionStatus.READY;
        state.videos = action.payload.videos;
      })
      .addCase(videosLoad.rejected, (state) => {
        state.status = StateActionStatus.READY;
      })
      .addCase(videoUpdate.fulfilled, (state, action) => {
        const { video } = action.payload;
        const index = state.videos.findIndex((curr) => curr.videoId === video.videoId);
        if (index !== -1) {
          state.videos[index] = { ...state.videos[index], ...video };
        }
      })
      .addCase(videoDelete.fulfilled, (state, action) => {
        state.videos = state.videos.filter((video) => video.videoId !== action.payload.videoId);
      });
  },
});

export const videosLoad = createAsyncThunk('videos/load', async () => {
  const videosRes = await axios.get<VideosRO>(`${APP_URL}/videos`);
  return videosRes.data;
});

export const videoUpdate = createAsyncThunk<
  VideoUpdateRO,
  { videoId: string; changes: VideoUpdatePayload },
  { rejectValue: ApiError }
>('videos/update', async ({ videoId, changes }, { rejectWithValue }) => {
  try {
    return await videoApi.update(videoId, changes);
  } catch (error) {
    return rejectWithValue(toApiError(error, 'Unable to update the video.'));
  }
});

export const videoDelete = createAsyncThunk<VideoDeleteRO, string, { rejectValue: ApiError }>(
  'videos/delete',
  async (videoId, { rejectWithValue }) => {
    try {
      return await videoApi.remove(videoId);
    } catch (error) {
      return rejectWithValue(toApiError(error, 'Unable to delete the video.'));
    }
  },
);

const selectVideoState = (state: RootState) => state.videos;

export const videosSelector = createSelector([selectVideoState], (videosState) => ({
  videos: videosState.videos,
  getVideo: (videoId: string) => {
    return videosState.videos.find((video) => video.videoId === videoId);
  },
  getVideoUrl: (videoId: string) => {
    const video = videosState.videos.find((video) => video.videoId === videoId);
    return resolveVideoUrl(video, ASSETS_ENDPOINT);
  },
}));

export const VideoActions = VideoSlice.actions;
export const VideoReducers = VideoSlice.reducer;
