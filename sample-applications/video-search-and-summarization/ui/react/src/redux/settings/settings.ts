// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { EVAMPipelines } from '../summary/summary';

/** Deployment-wide defaults for new runs (mirrors pipeline-manager `/app/settings`). */
export interface SettingsValues {
  chunkDuration: number;
  samplingFrame: number;
  frameOverlap: number;
  evamPipeline: EVAMPipelines;
  produceFinalSummary: boolean;
  audioEnabled: boolean;
  audioUseFullTranscriptSummary: boolean;

  framePrompt: string;
  summaryMapPrompt: string;
  summaryReducePrompt: string;
  summarySinglePrompt: string;
  audioSummaryMapPrompt: string;
  audioSummaryReducePrompt: string;
  audioSummarySinglePrompt: string;

  searchMaxResults: number;
  searchMinPeakScore: number;
  searchAutoRefresh: boolean;
}

export type SettingsKey = keyof SettingsValues;

export interface SettingsLimits {
  /** Most frames the VLM accepts per chunk: frames per chunk + overlap. */
  multiFrame: number;
  chunkDurationMin: number;
  chunkDurationMax: number;
  samplingFrameMin: number;
  searchMaxResultsMax: number;
  promptMaxLength: number;
}

export interface SettingsRO {
  values: SettingsValues;
  factory: SettingsValues;
  overrides: Partial<SettingsValues>;
  updatedAt: string | null;
  limits: SettingsLimits;
}

export interface SummaryPresetValues {
  chunkDuration: number;
  samplingFrame: number;
  frameOverlap: number;
  evamPipeline: EVAMPipelines;
}

export interface SummaryPreset extends SummaryPresetValues {
  id: string;
  name: string;
  builtIn: boolean;
  createdAt?: string;
}

export interface DeploymentModel {
  role: 'captioning' | 'summarization' | 'detection' | 'embedding';
  model: string | null;
  device: string | null;
}

export const PROMPT_KEYS = [
  'framePrompt',
  'summaryMapPrompt',
  'summaryReducePrompt',
  'summarySinglePrompt',
  'audioSummaryMapPrompt',
  'audioSummaryReducePrompt',
  'audioSummarySinglePrompt',
] as const satisfies readonly SettingsKey[];

export const PRESET_KEYS = [
  'chunkDuration',
  'samplingFrame',
  'frameOverlap',
  'evamPipeline',
] as const satisfies readonly (keyof SummaryPresetValues)[];

/** The preset whose sampling values all equal `values`, if any. */
export const matchPreset = (presets: SummaryPreset[], values: SummaryPresetValues) =>
  presets.find((preset) => PRESET_KEYS.every((key) => preset[key] === values[key]));
