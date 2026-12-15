// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import {
  PROMPT_KEYS,
  SettingsKey,
  SettingsLimits,
  SettingsValues,
  SummaryPresetValues,
} from '../../redux/settings/settings';

export type SettingsErrors = Partial<Record<SettingsKey, string>>;

const isInt = (value: number) => Number.isInteger(value);

/** Checks a sampling set (defaults or a preset); messages are i18n keys. */
export const validateSampling = (values: SummaryPresetValues, limits: SettingsLimits): SettingsErrors => {
  const errors: SettingsErrors = {};
  const { chunkDuration, samplingFrame, frameOverlap } = values;
  if (!isInt(chunkDuration) || chunkDuration < limits.chunkDurationMin || chunkDuration > limits.chunkDurationMax) {
    errors.chunkDuration = 'settingsErrChunkDuration';
  }
  if (!isInt(samplingFrame) || samplingFrame < limits.samplingFrameMin) {
    errors.samplingFrame = 'settingsErrSamplingFrame';
  }
  if (!isInt(frameOverlap) || frameOverlap < 0) {
    errors.frameOverlap = 'settingsErrFrameOverlap';
  } else if (!errors.samplingFrame && samplingFrame + frameOverlap > limits.multiFrame) {
    errors.frameOverlap = 'settingsErrMultiFrame';
  }
  return errors;
};

/** Client-side mirror of the server's checks, so Save is only offered for values it accepts. */
export const validateSettings = (
  values: SettingsValues,
  limits: SettingsLimits,
  features: { summary: boolean; search: boolean },
): SettingsErrors => {
  const errors: SettingsErrors = features.summary ? validateSampling(values, limits) : {};
  if (features.summary) {
    for (const key of PROMPT_KEYS) {
      const prompt = values[key];
      if (!prompt.trim()) errors[key] = 'settingsErrPromptEmpty';
      else if (prompt.length > limits.promptMaxLength) errors[key] = 'settingsErrPromptLong';
    }
  }
  if (features.search) {
    const max = values.searchMaxResults;
    if (!isInt(max) || max < 1 || max > limits.searchMaxResultsMax) errors.searchMaxResults = 'settingsErrMaxResults';
    const peak = values.searchMinPeakScore;
    if (!Number.isFinite(peak) || peak < 0 || peak > 1) errors.searchMinPeakScore = 'settingsErrMinPeak';
  }
  return errors;
};

/** Keys whose draft value differs from `base`. */
export const changedKeys = (draft: SettingsValues, base: SettingsValues): SettingsKey[] =>
  (Object.keys(draft) as SettingsKey[]).filter((key) => draft[key] !== base[key]);

/** Approximate chunk count for a video; `null` while its length is unknown. */
export const estimateChunks = (durationSec: number | null | undefined, chunkDuration: number) =>
  durationSec && durationSec > 0 && chunkDuration > 0 ? Math.max(1, Math.ceil(durationSec / chunkDuration)) : null;
