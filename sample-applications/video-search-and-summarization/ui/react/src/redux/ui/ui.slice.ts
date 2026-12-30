// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { createSelector, createSlice, PayloadAction } from '@reduxjs/toolkit';
import { AppView, MuxFeatures, OpenPromptModal, SettingsTab, UISliceState, VideosTab } from './ui.model';
import { RootState } from '../store';
import { SearchAdd } from '../search/searchSlice';
import { FEATURE_SEARCH, FEATURE_SUMMARY } from '../../config';
import { FEATURE_STATE } from '../../utils/constant';
import { searchIndexKind } from '../../utils/featureFlags';

// Determine initial mux based on feature flags
const getInitialMux = (): MuxFeatures => {
  const hasSearch = FEATURE_SEARCH === FEATURE_STATE.ON;
  const hasSummary = FEATURE_SUMMARY === FEATURE_STATE.ON;

  // If only search is enabled, default to search
  if (hasSearch && !hasSummary) {
    return MuxFeatures.SEARCH;
  }

  // Otherwise default to summary
  return MuxFeatures.SUMMARY;
};

export const SIDEBAR_COLLAPSED_KEY = 'vss-sidebar-collapsed';
/** The user's sidebar width in rem (see usePanelResize). */
export const SIDEBAR_WIDTH_KEY = 'vss-sidebar-width';

const readSidebarCollapsed = (): boolean => {
  try {
    return localStorage.getItem(SIDEBAR_COLLAPSED_KEY) === 'true';
  } catch {
    return false;
  }
};

// Renamed when the rail became closed by default, so earlier saved "open" states don't carry over.
export const RAIL_OPEN_KEY = 'vss-right-rail-expanded';

const readRailOpen = (): boolean => {
  try {
    return localStorage.getItem(RAIL_OPEN_KEY) === 'true';
  } catch {
    return false;
  }
};

export const SHOW_DETECTIONS_KEY = 'vss-show-detections';

const readShowDetections = (): boolean => {
  if (searchIndexKind() === 'captions') return false;
  try {
    return localStorage.getItem(SHOW_DETECTIONS_KEY) !== 'false';
  } catch {
    return true;
  }
};

export const initialState: UISliceState = {
  promptEditing: null,
  selectedMux: getInitialMux(),
  groupByTag: false,
  showVideoGroups: false,
  view: AppView.MAIN,
  videosTab: VideosTab.VIDEOS,
  settingsTab: null,
  sidebarCollapsed: readSidebarCollapsed(),
  railOpen: readRailOpen(),
  showDetections: readShowDetections(),
};

export const UISlice = createSlice({
  name: 'ui',
  initialState,
  reducers: {
    openPromptModal: (state: UISliceState, action: PayloadAction<OpenPromptModal>) => {
      const { heading, openToken, prompt } = action.payload;

      const vars: Set<string> = new Set();

      const varsReg = new RegExp(/%\w+%/, 'gi');

      if (prompt) {
        const matches = prompt.matchAll(varsReg);
        for (const match of matches) {
          vars.add(match[0]);
        }
      }

      state.promptEditing = {
        open: openToken,
        heading,
        prompt,
        submitValue: null,
        vars: Array.from(vars),
      };
    },

    submitPromptModal: (state: UISliceState, action: PayloadAction<string>) => {
      if (state.promptEditing) {
        state.promptEditing.submitValue = action.payload;
      }
    },

    // Choosing summary or search always shows that view, so flows that end by
    // opening a summary or search result leave the Videos page.
    setMux: (state: UISliceState, action: PayloadAction<MuxFeatures>) => {
      state.selectedMux = action.payload;
      state.view = AppView.MAIN;
    },

    openVideos: (state: UISliceState, action: PayloadAction<VideosTab | undefined>) => {
      state.view = AppView.VIDEOS;
      if (action.payload) {
        state.videosTab = action.payload;
      }
    },

    setVideosTab: (state: UISliceState, action: PayloadAction<VideosTab>) => {
      state.videosTab = action.payload;
    },

    /** `null` opens the first tab the deployment offers. */
    openSettings: (state: UISliceState, action: PayloadAction<SettingsTab | null | undefined>) => {
      state.view = AppView.SETTINGS;
      if (action.payload !== undefined) state.settingsTab = action.payload;
    },

    closeVideos: (state: UISliceState) => {
      state.view = AppView.MAIN;
    },

    toggleSidebar: (state: UISliceState) => {
      state.sidebarCollapsed = !state.sidebarCollapsed;
    },

    toggleRail: (state: UISliceState) => {
      state.railOpen = !state.railOpen;
    },

    toggleDetections: (state: UISliceState) => {
      state.showDetections = !state.showDetections;
    },

    closePrompt: (state: UISliceState) => {
      state.promptEditing = null;
    },

    toggleGroupByTag: (state: UISliceState) => {
      state.groupByTag = !state.groupByTag;
      state.showVideoGroups = state.groupByTag;
    },

    toggleVideoGroups: (state: UISliceState) => {
      state.showVideoGroups = !state.showVideoGroups;
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(SearchAdd.pending, (state) => {
        state.showVideoGroups = false;
        state.groupByTag = false;
      })
      .addCase(SearchAdd.fulfilled, (state) => {
        state.showVideoGroups = false;
        state.groupByTag = false;
      });
  },
});

const selectUIState = (state: RootState) => state.ui;

export const uiSelector = createSelector([selectUIState], (uiState) => ({
  openerToken: uiState.promptEditing?.open ?? null,
  promptSubmitValue: uiState.promptEditing?.submitValue ?? null,
  modalHeading: uiState.promptEditing?.heading ?? '',
  modalPrompt: uiState.promptEditing?.prompt ?? '',
  modalPromptVars: uiState.promptEditing?.vars ?? [],
  selectedMux: uiState.selectedMux,
  groupByTag: uiState.groupByTag,
  showVideoGroups: uiState.showVideoGroups,
  view: uiState.view,
  videosTab: uiState.videosTab,
  settingsTab: uiState.settingsTab,
  sidebarCollapsed: uiState.sidebarCollapsed,
  railOpen: uiState.railOpen,
  showDetections: uiState.showDetections,
}));

export const UIReducer = UISlice.reducer;
export const UIActions = UISlice.actions;
