// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import type { AppDispatch } from './store';
import { SummaryActions } from './summary/summarySlice';
import { VideoChunkActions } from './summary/videoChunkSlice';
import { VideoFramesAction } from './summary/videoFrameSlice';
import { SearchActions } from './search/searchSlice';
import { UIActions } from './ui/ui.slice';
import { MuxFeatures } from './ui/ui.model';

/** Shows a summary from anywhere in the app (sidebar, deep link, Back button). */
export const openSummary = (stateId: string) => (dispatch: AppDispatch) => {
  dispatch(SummaryActions.selectSummary(stateId));
  dispatch(VideoChunkActions.setSelectedSummary(stateId));
  dispatch(VideoFramesAction.selectSummary(stateId));
  dispatch(UIActions.setMux(MuxFeatures.SUMMARY));
};

/** Shows a search query's results from anywhere in the app. */
export const openQuery = (queryId: string) => (dispatch: AppDispatch) => {
  dispatch(SearchActions.selectQuery(queryId));
  dispatch(UIActions.setMux(MuxFeatures.SEARCH));
};
