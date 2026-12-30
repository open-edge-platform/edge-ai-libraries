// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { Provider } from 'react-redux';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import SettingsPage from '../components/Settings/SettingsPage';
import { estimateChunks, validateSampling, validateSettings } from '../components/Settings/settingsForm';
import { SettingsLimits, SettingsRO, SettingsValues } from '../redux/settings/settings';
import { EVAMPipelines } from '../redux/summary/summary';
import { createTestStore } from './testUtils';

const api = vi.hoisted(() => ({
  get: vi.fn(),
  save: vi.fn(),
  reset: vi.fn(),
  presets: vi.fn(),
  createPreset: vi.fn(),
  deletePreset: vi.fn(),
  models: vi.fn(),
}));

vi.mock('../redux/settings/settingsApi', () => ({ settingsApi: api }));
vi.mock('../redux/video/videoApi', () => ({
  videoApi: { systemConfig: vi.fn(async () => ({ meta: { evamPipelines: [] } })) },
  toApiError: (_error: unknown, fallback: string) => new Error(fallback),
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock('../config.ts', () => ({
  APP_URL: 'http://localhost:3000',
  ASSETS_ENDPOINT: '',
  SOCKET_APPEND: 'CONFIG_OFF',
  FEATURE_MUX: 'ATOMIC',
  FEATURE_SEARCH: 'FEATURE_ON',
  FEATURE_SUMMARY: 'FEATURE_ON',
  FEATURE_CAMERA_CONFIG: 'FEATURE_OFF',
  FEATURE_LIVE_STREAMS: 'FEATURE_OFF',
  APP_SUBTITLE: 'Open Edge Platform',
  APP_VERSION: '2026.2.0',
  DOCS_BASE_URL: 'https://docs.example/dev',
  DOCS_VERSION: '2026.2',
}));

const limits: SettingsLimits = {
  multiFrame: 12,
  chunkDurationMin: 2,
  chunkDurationMax: 600,
  samplingFrameMin: 2,
  searchMaxResultsMax: 20,
  promptMaxLength: 100,
};

const factory: SettingsValues = {
  chunkDuration: 8,
  samplingFrame: 8,
  frameOverlap: 0,
  evamPipeline: EVAMPipelines.OBJECT_DETECTION,
  produceFinalSummary: true,
  audioEnabled: true,
  audioUseFullTranscriptSummary: false,
  framePrompt: 'frame',
  summaryMapPrompt: 'map',
  summaryReducePrompt: 'reduce',
  summarySinglePrompt: 'single',
  audioSummaryMapPrompt: 'audio map',
  audioSummaryReducePrompt: 'audio reduce',
  audioSummarySinglePrompt: 'audio single',
  searchMaxResults: 10,
  searchMinPeakScore: 0,
  searchAutoRefresh: true,
};

const settingsRO = (overrides: Partial<SettingsValues> = {}): SettingsRO => ({
  values: { ...factory, ...overrides },
  factory,
  overrides,
  updatedAt: null,
  limits,
});

describe('settings form helpers', () => {
  const sampling = {
    chunkDuration: 8,
    samplingFrame: 8,
    frameOverlap: 0,
    evamPipeline: EVAMPipelines.OBJECT_DETECTION,
  };

  it('accepts values inside the limits', () => {
    expect(validateSampling(sampling, limits)).toEqual({});
    expect(validateSampling({ ...sampling, samplingFrame: 10, frameOverlap: 2 }, limits)).toEqual({});
  });

  it('flags each out-of-range or non-integer value', () => {
    expect(validateSampling({ ...sampling, chunkDuration: 1 }, limits)).toEqual({
      chunkDuration: 'settingsErrChunkDuration',
    });
    expect(validateSampling({ ...sampling, chunkDuration: NaN }, limits)).toHaveProperty('chunkDuration');
    expect(validateSampling({ ...sampling, samplingFrame: 1 }, limits)).toEqual({
      samplingFrame: 'settingsErrSamplingFrame',
    });
    expect(validateSampling({ ...sampling, frameOverlap: -1 }, limits)).toEqual({
      frameOverlap: 'settingsErrFrameOverlap',
    });
    expect(validateSampling({ ...sampling, samplingFrame: 10, frameOverlap: 3 }, limits)).toEqual({
      frameOverlap: 'settingsErrMultiFrame',
    });
  });

  it('checks prompts and search values only for the deployed features', () => {
    const bad = {
      ...factory,
      framePrompt: '  ',
      summaryMapPrompt: 'x'.repeat(101),
      searchMaxResults: 21,
      searchMinPeakScore: 1.5,
    };
    expect(validateSettings(bad, limits, { summary: true, search: false })).toEqual({
      framePrompt: 'settingsErrPromptEmpty',
      summaryMapPrompt: 'settingsErrPromptLong',
    });
    expect(validateSettings(bad, limits, { summary: false, search: true })).toEqual({
      searchMaxResults: 'settingsErrMaxResults',
      searchMinPeakScore: 'settingsErrMinPeak',
    });
  });

  it('estimates chunks only for a known length', () => {
    expect(estimateChunks(null, 8)).toBeNull();
    expect(estimateChunks(0, 8)).toBeNull();
    expect(estimateChunks(17, 8)).toBe(3);
    expect(estimateChunks(4, 8)).toBe(1);
  });
});

describe('SettingsPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.models.mockResolvedValue([{ role: 'captioning', model: 'Qwen', device: 'CPU' }]);
    api.presets.mockResolvedValue([]);
  });

  const renderPage = (settings: SettingsRO) => {
    api.get.mockResolvedValue(settings);
    const store = createTestStore({ settings: { settings, status: 'ready' } });
    render(
      <Provider store={store}>
        <SettingsPage />
      </Provider>,
    );
    return store;
  };

  const input = (id: string) => document.getElementById(id) as HTMLInputElement;

  it('saves only after a valid edit', async () => {
    api.save.mockImplementation(async (values: SettingsValues) => settingsRO({ chunkDuration: values.chunkDuration }));
    const store = renderPage(settingsRO());

    const save = screen.getByTestId('settings-save');
    expect(save).toBeDisabled();

    fireEvent.change(input('settings-sampling-frame'), { target: { value: '12' } });
    fireEvent.change(input('settings-frame-overlap'), { target: { value: '2' } });
    expect(save).toBeDisabled();
    expect(screen.getByTestId('settings-footer')).toHaveTextContent('settingsHasErrors');

    fireEvent.change(input('settings-sampling-frame'), { target: { value: '8' } });
    fireEvent.change(input('settings-frame-overlap'), { target: { value: '0' } });
    fireEvent.change(input('settings-chunk-duration'), { target: { value: '30' } });
    expect(save).toBeEnabled();
    fireEvent.click(save);

    await waitFor(() => expect(api.save).toHaveBeenCalledWith(expect.objectContaining({ chunkDuration: 30 })));
    await waitFor(() => expect(store.getState().settings.settings?.values.chunkDuration).toBe(30));
    expect(store.getState().search.defaultTopK).toBe(10);
  });

  it('resets every override after confirmation', async () => {
    api.reset.mockResolvedValue(settingsRO());
    renderPage(settingsRO({ chunkDuration: 30 }));

    fireEvent.click(screen.getByRole('button', { name: 'settingsResetAll' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'settingsResetAll' }));

    await waitFor(() => expect(api.reset).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(input('settings-chunk-duration').value).toBe('8'));
  });

  it('steps the minimum match score up from 0 by 0.05, not straight to 1', () => {
    renderPage(settingsRO());
    const field = input('settings-search-min-peak');
    const stepper = (cls: string) => field.closest('.cds--number')!.querySelector(`button.${cls}`) as HTMLElement;
    expect(field.value).toBe('0');

    fireEvent.click(stepper('up-icon'));
    expect(field.value).toBe('0.05');
    fireEvent.click(stepper('up-icon'));
    expect(field.value).toBe('0.1');
    fireEvent.click(stepper('down-icon'));
    fireEvent.click(stepper('down-icon'));
    expect(field.value).toBe('0');
    fireEvent.click(stepper('down-icon'));
    expect(field.value).toBe('0');
  });

  it('shows the deployed models read-only', async () => {
    renderPage(settingsRO());
    const table = await screen.findByTestId('settings-models');
    await waitFor(() => expect(table).toHaveTextContent('Qwen'));
    expect(within(table).queryByRole('textbox')).toBeNull();
  });
});
