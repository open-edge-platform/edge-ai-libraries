// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
export interface PromptEditing {
  open: string;
  heading: string;
  prompt: string;
  submitValue: string | null;
  vars: string[];
}

export enum MuxFeatures {
  SEARCH,
  SUMMARY,
}

export enum AppView {
  MAIN = 'main',
  VIDEOS = 'videos',
  SETTINGS = 'settings',
}

export enum SettingsTab {
  PIPELINE = 'pipeline',
  PROMPTS = 'prompts',
  PRESETS = 'presets',
  ABOUT = 'about',
}

export enum VideosTab {
  VIDEOS = 'videos',
  STREAMS = 'streams',
}

export interface UISliceState {
  promptEditing: PromptEditing | null;
  selectedMux: MuxFeatures;
  groupByTag: boolean;
  showVideoGroups: boolean;
  view: AppView;
  videosTab: VideosTab;
  /** Open Settings tab; unset opens the first tab the deployment offers. */
  settingsTab?: SettingsTab | null;
  sidebarCollapsed: boolean;
  railOpen: boolean;
  /** Highlight what matched each search hit (detector box or scene chip). */
  showDetections: boolean;
}
export interface OpenPromptModal {
  heading: string;
  prompt: string;
  openToken: string;
}
