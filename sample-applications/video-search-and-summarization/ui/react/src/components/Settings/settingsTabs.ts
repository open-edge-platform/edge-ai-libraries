// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { SettingsTab } from '../../redux/ui/ui.model';

/** Settings tabs in display order; summary-only tabs are hidden in search-only deployments. */
export const availableSettingsTabs = (features: { summary: boolean; search: boolean }): SettingsTab[] => [
  SettingsTab.PIPELINE,
  ...(features.summary ? [SettingsTab.PROMPTS, SettingsTab.PRESETS] : []),
  SettingsTab.ABOUT,
];
