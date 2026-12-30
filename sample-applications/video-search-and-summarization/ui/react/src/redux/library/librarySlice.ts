// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { createSlice, PayloadAction } from '@reduxjs/toolkit';
import { RootState } from '../store';

export interface LibraryState {
  /** Videos this browser has queued for search indexing and not seen finish. */
  searchPending: string[];
}

export const initialLibraryState: LibraryState = {
  searchPending: [],
};

export const LibrarySlice = createSlice({
  name: 'library',
  initialState: initialLibraryState,
  reducers: {
    markSearchPending: (state, action: PayloadAction<string[]>) => {
      const pending = new Set(state.searchPending);
      action.payload.forEach((videoId) => pending.add(videoId));
      state.searchPending = [...pending];
    },
    clearSearchPending: (state, action: PayloadAction<string[]>) => {
      const done = new Set(action.payload);
      state.searchPending = state.searchPending.filter((videoId) => !done.has(videoId));
    },
  },
});

export const selectSearchPending = (state: RootState) => state.library.searchPending;

export const LibraryActions = LibrarySlice.actions;
export const LibraryReducer = LibrarySlice.reducer;
