// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { createAsyncThunk, createSlice } from '@reduxjs/toolkit';
import { FEATURE_SEARCH } from '../../config';
import { FEATURE_STATE } from '../../utils/constant';
import { LoadRefreshConfig, LoadSearchConfig, SearchActions } from '../search/searchSlice';
import type { RootState } from '../store';
import { toApiError } from '../video/videoApi';
import { DeploymentModel, SettingsRO, SettingsValues, SummaryPreset, SummaryPresetValues } from './settings';
import { settingsApi } from './settingsApi';

export interface SettingsState {
  settings: SettingsRO | null;
  presets: SummaryPreset[];
  models: DeploymentModel[] | null;
  status: 'idle' | 'loading' | 'ready' | 'error';
  error: string | null;
  saving: boolean;
}

export const initialSettingsState: SettingsState = {
  settings: null,
  presets: [],
  models: null,
  status: 'idle',
  error: null,
  saving: false,
};

type ThunkApi = { rejectValue: string; state: RootState };

/** Pushes saved defaults owned by other slices (and server configs they cache) into those slices. */
const applyToApp = (settings: SettingsRO, dispatch: (action: unknown) => unknown, refreshServer: boolean) => {
  dispatch(SearchActions.setDefaultTopK(settings.values.searchMaxResults));
  if (refreshServer && FEATURE_SEARCH === FEATURE_STATE.ON) {
    dispatch(LoadSearchConfig());
    dispatch(LoadRefreshConfig());
  }
};

export const loadSettings = createAsyncThunk<{ settings: SettingsRO; presets: SummaryPreset[] }, void, ThunkApi>(
  'settings/load',
  async (_, { dispatch, rejectWithValue }) => {
    try {
      const [settings, presets] = await Promise.all([settingsApi.get(), settingsApi.presets()]);
      applyToApp(settings, dispatch, false);
      return { settings, presets };
    } catch (error) {
      return rejectWithValue(toApiError(error, 'Unable to load settings.').message);
    }
  },
);

export const saveSettings = createAsyncThunk<SettingsRO, Partial<SettingsValues>, ThunkApi>(
  'settings/save',
  async (values, { dispatch, rejectWithValue }) => {
    try {
      const settings = await settingsApi.save(values);
      applyToApp(settings, dispatch, true);
      return settings;
    } catch (error) {
      return rejectWithValue(toApiError(error, 'Unable to save settings.').message);
    }
  },
);

export const resetSettings = createAsyncThunk<SettingsRO, void, ThunkApi>(
  'settings/reset',
  async (_, { dispatch, rejectWithValue }) => {
    try {
      const settings = await settingsApi.reset();
      applyToApp(settings, dispatch, true);
      return settings;
    } catch (error) {
      return rejectWithValue(toApiError(error, 'Unable to restore the defaults.').message);
    }
  },
);

export const createPreset = createAsyncThunk<SummaryPreset, SummaryPresetValues & { name: string }, ThunkApi>(
  'settings/createPreset',
  async (preset, { rejectWithValue }) => {
    try {
      return await settingsApi.createPreset(preset);
    } catch (error) {
      return rejectWithValue(toApiError(error, 'Unable to save the preset.').message);
    }
  },
);

export const deletePreset = createAsyncThunk<string, string, ThunkApi>(
  'settings/deletePreset',
  async (id, { rejectWithValue }) => {
    try {
      await settingsApi.deletePreset(id);
      return id;
    } catch (error) {
      return rejectWithValue(toApiError(error, 'Unable to delete the preset.').message);
    }
  },
);

export const loadModels = createAsyncThunk<DeploymentModel[], void, ThunkApi>(
  'settings/models',
  async (_, { rejectWithValue }) => {
    try {
      return await settingsApi.models();
    } catch (error) {
      return rejectWithValue(toApiError(error, 'Unable to load the models.').message);
    }
  },
);

const SettingsSlice = createSlice({
  name: 'settings',
  initialState: initialSettingsState,
  reducers: {},
  extraReducers: (builder) => {
    builder
      .addCase(loadSettings.pending, (state) => {
        state.status = 'loading';
        state.error = null;
      })
      .addCase(loadSettings.fulfilled, (state, action) => {
        state.status = 'ready';
        state.settings = action.payload.settings;
        state.presets = action.payload.presets;
      })
      .addCase(loadSettings.rejected, (state, action) => {
        state.status = 'error';
        state.error = action.payload ?? 'Unable to load settings.';
      })
      .addCase(loadModels.fulfilled, (state, action) => {
        state.models = action.payload;
      })
      .addCase(createPreset.fulfilled, (state, action) => {
        state.presets.push(action.payload);
      })
      .addCase(deletePreset.fulfilled, (state, action) => {
        state.presets = state.presets.filter((preset) => preset.id !== action.payload);
      });

    for (const thunk of [saveSettings, resetSettings]) {
      builder
        .addCase(thunk.pending, (state) => {
          state.saving = true;
        })
        .addCase(thunk.fulfilled, (state, action) => {
          state.saving = false;
          state.settings = action.payload;
          state.status = 'ready';
        })
        .addCase(thunk.rejected, (state) => {
          state.saving = false;
        });
    }
  },
});

export const SettingsReducer = SettingsSlice.reducer;
export const settingsSelector = (state: RootState) => state.settings;
