// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import axios from 'axios';
import { APP_URL } from '../../config';
import { DeploymentModel, SettingsRO, SettingsValues, SummaryPreset, SummaryPresetValues } from './settings';

export const settingsApi = {
  async get() {
    return (await axios.get<SettingsRO>(`${APP_URL}/app/settings`)).data;
  },
  async save(values: Partial<SettingsValues>) {
    return (await axios.put<SettingsRO>(`${APP_URL}/app/settings`, values)).data;
  },
  async reset() {
    return (await axios.delete<SettingsRO>(`${APP_URL}/app/settings`)).data;
  },
  async presets() {
    return (await axios.get<SummaryPreset[]>(`${APP_URL}/app/settings/presets`)).data;
  },
  async createPreset(preset: SummaryPresetValues & { name: string }) {
    return (await axios.post<SummaryPreset>(`${APP_URL}/app/settings/presets`, preset)).data;
  },
  async deletePreset(id: string) {
    await axios.delete(`${APP_URL}/app/settings/presets/${encodeURIComponent(id)}`);
  },
  async models() {
    return (await axios.get<DeploymentModel[]>(`${APP_URL}/app/models`)).data;
  },
};
