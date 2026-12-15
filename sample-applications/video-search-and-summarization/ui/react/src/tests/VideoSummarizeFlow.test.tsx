// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import React from 'react';
import { describe, it, expect, vi, beforeAll, beforeEach, afterEach, afterAll } from 'vitest';
import type { Mock } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const MOCK_APP_URL = 'http://localhost/api';

vi.stubEnv('VITE_BACKEND_SERVICE_ENDPOINT', MOCK_APP_URL);
vi.stubEnv('VITE_ASSETS_ENDPOINT', 'http://localhost/assets');
vi.stubEnv('VITE_SOCKET_APPEND', '/socket');
vi.stubEnv('VITE_FEATURE_SUMMARY', 'on');
vi.stubEnv('VITE_FEATURE_SEARCH', 'on');
vi.stubEnv('VITE_FEATURE_MUX', 'on');

vi.mock('axios', () => {
  const post = vi.fn();
  const get = vi.fn();
  const axiosMock = {
    post,
    get,
    isAxiosError: (error: unknown): error is { isAxiosError?: boolean } =>
      Boolean(error && (error as { isAxiosError?: boolean }).isAxiosError),
  };
  return { default: axiosMock, __esModule: true };
});

import axios from 'axios';
const axiosMockInstance = axios as unknown as { get: Mock; post: Mock; isAxiosError: (error: unknown) => boolean };

const dispatchMock = vi.fn();
const addSummaryActionMock = vi.fn();
const selectSummaryActionMock = vi.fn();
const setSelectedSummaryMock = vi.fn();
const selectFrameSummaryMock = vi.fn();
const closePromptActionMock = vi.fn();
const setMuxActionMock = vi.fn();
const videosLoadMock = vi.fn();

const mockState = {
  search: {
    searchQueries: [],
    suggestedTags: ['tag-alpha', 'tag-beta'],
    unreads: [],
    selectedQuery: null,
    triggerLoad: false,
  },
  video: {
    videos: [],
  },
};

const mockSystemConfig = {
  multiFrame: 16,
  framePrompt: 'frame prompt',
  summaryMapPrompt: 'map prompt',
  summaryReducePrompt: 'reduce prompt',
  summarySinglePrompt: 'single prompt',
  evamPipeline: 'pipeline-a',
  meta: {
    evamPipelines: [{ name: 'Pipeline A', value: 'pipeline-a' }],
    defaultAudioModel: 'audio-model-1',
    audioModels: [{ display_name: 'Audio Model', model_id: 'audio-model-1' }],
  },
};

const summaryUiState = {
  stateId: 'state-123',
  summary: 'Summary content',
  userInputs: {},
  chunkingStatus: 'complete',
  videoSummaryStatus: 'complete',
  inferenceConfig: {},
  chunks: [],
  frames: [],
  frameSummaries: [],
  frameSummaryStatus: {},
  systemConfig: mockSystemConfig,
  videoId: 'video-123',
  title: 'custom-summary',
};

vi.mock('styled-components', () => {
  const createStyled = (tag: React.ElementType) =>
    React.forwardRef<any, any>(({ children, ...rest }, ref) => {
      // Like styled-components, keep transient ($-prefixed) props off the DOM.
      const domProps = Object.fromEntries(Object.entries(rest).filter(([key]) => !key.startsWith('$')));
      return React.createElement(tag, { ref, ...domProps }, children);
    });

  const styledFactory: any = new Proxy(() => {}, {
    apply:
      (_target, _thisArg, [tag]: [React.ElementType]) =>
      (..._styles: TemplateStringsArray[]) =>
        createStyled(tag),
    get: (_target, prop: string | symbol) => {
      if (prop === 'default') {
        return styledFactory;
      }
      if (prop === '__esModule') {
        return true;
      }
      const tag = typeof prop === 'string' ? prop : String(prop);
      return (..._styles: TemplateStringsArray[]) => createStyled(tag as React.ElementType);
    },
  });

  return {
    default: styledFactory,
    css: () => '',
    ThemeProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  };
});

vi.mock('@carbon/icons-react', () => ({
  Information: () => <span data-testid='info-icon' />,
  ArrowRight: () => <span />,
  Checkmark: () => <span />,
  MagicWand: () => <span />,
  Time: () => <span />,
}));

vi.mock('@carbon/react', () => {
  const createSimple = (tag: string) =>
    React.forwardRef<HTMLElement, any>(({ children, ...props }, ref) =>
      React.createElement(tag, { ref, ...props }, children),
    );

  const Button = createSimple('button');
  const ModalBody = createSimple('div');
  const ModalFooter = createSimple('div');
  const ProgressBar = ({ label, helperText }: { label?: string; helperText?: string }) => (
    <div data-testid='progress'>
      {label}
      {helperText}
    </div>
  );
  const TextInput = React.forwardRef<HTMLInputElement, any>(({ id, labelText, value = '', onChange, ...rest }, ref) => (
    <label htmlFor={id} style={{ display: 'block' }}>
      {typeof labelText === 'string' ? labelText : null}
      <input ref={ref} id={id} value={value} onChange={(event) => onChange?.(event)} {...rest} />
    </label>
  ));
  const NumberInput = ({ id, value = 0, onChange, label, labelText }: any) => (
    <label htmlFor={id} style={{ display: 'block' }}>
      {labelText ?? label}
      <input
        id={id}
        type='number'
        value={value}
        onChange={(event) => onChange?.(event, { value: event.target.value })}
      />
    </label>
  );
  const MultiSelect = ({ items = [], id, label }: any) => (
    <div id={id} aria-label={label} role='listbox'>
      {items.map((item: string) => (
        <div key={item}>{item}</div>
      ))}
    </div>
  );
  const Checkbox = ({ id, labelText, defaultChecked = false, onChange }: any) => {
    const [checked, setChecked] = React.useState(defaultChecked);
    return (
      <label htmlFor={id} style={{ display: 'block' }}>
        <input
          id={id}
          type='checkbox'
          checked={checked}
          onChange={(event) => {
            setChecked(event.target.checked);
            onChange?.(event, { checked: event.target.checked });
          }}
        />
        {labelText}
      </label>
    );
  };
  const Select = React.forwardRef<HTMLSelectElement, any>(({ id, labelText, children, onChange, ...rest }, ref) => (
    <label htmlFor={id} style={{ display: 'block' }}>
      {labelText}
      <select ref={ref} id={id} onChange={(event) => onChange?.(event)} {...rest}>
        {children}
      </select>
    </label>
  ));
  const SelectItem = ({ value, text }: { value: string; text: string }) => <option value={value}>{text}</option>;
  const Accordion = ({ children }: { children: React.ReactNode }) => <div>{children}</div>;
  const AccordionItem = ({ title, children, onHeadingClick }: any) => (
    <div>
      <button type='button' onClick={() => onHeadingClick?.()}>
        {title}
      </button>
      <div>{children}</div>
    </div>
  );
  const Toggletip = ({ children }: { children: React.ReactNode }) => <span>{children}</span>;
  const ToggletipButton = ({ children, ...rest }: any) => <button {...rest}>{children}</button>;
  const ToggletipContent = ({ children }: { children: React.ReactNode }) => <span>{children}</span>;
  const Toggle = ({ id, toggled, disabled, onToggle }: any) => (
    <input
      id={id}
      type='checkbox'
      role='switch'
      checked={toggled}
      disabled={disabled}
      onChange={(event) => onToggle?.(event.target.checked)}
    />
  );

  return {
    Button,
    ModalBody,
    ModalFooter,
    MultiSelect,
    NumberInput,
    ProgressBar,
    Select,
    SelectItem,
    TextInput,
    Checkbox,
    Accordion,
    AccordionItem,
    Toggletip,
    ToggletipButton,
    ToggletipContent,
    Toggle,
  };
});

vi.mock('../redux/store', () => ({
  useAppDispatch: () => dispatchMock,
  useAppSelector: (selector: (state: typeof mockState) => unknown) => selector(mockState as never),
}));

vi.mock('../redux/search/searchSlice', () => ({
  SearchSelector: (state: typeof mockState) => ({
    queries: [],
    selectedQueryId: null,
    unreads: [],
    triggerLoad: false,
    selectedQuery: null,
    suggestedTags: state.search.suggestedTags,
    queriesInProgress: [],
    queriesWithErrors: [],
    isSelectedInProgress: false,
    isSelectedHasError: false,
    selectedResults: [],
  }),
}));

vi.mock('../redux/summary/summarySlice', () => ({
  SummaryActions: {
    addSummary: addSummaryActionMock,
    selectSummary: selectSummaryActionMock,
  },
}));

vi.mock('../redux/summary/videoChunkSlice', () => ({
  VideoChunkActions: { setSelectedSummary: setSelectedSummaryMock },
}));

vi.mock('../redux/summary/videoFrameSlice', () => ({
  VideoFramesAction: { selectSummary: selectFrameSummaryMock },
}));

vi.mock('../redux/ui/ui.slice', () => ({
  UIActions: {
    closePrompt: closePromptActionMock,
    setMux: setMuxActionMock,
  },
}));

vi.mock('../redux/ui/ui.model', () => ({
  MuxFeatures: { SUMMARY: 'SUMMARY' },
}));

vi.mock('../redux/video/videoSlice', () => ({
  videosLoad: videosLoadMock,
  videosSelector: (state: any) => state.video,
}));

vi.mock('../components/Prompts/PromptInput', () => ({
  PromptInput: ({ label }: { label: string }) => <div data-testid={`prompt-${label}`} />,
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, defaultOrOptions?: unknown) => {
      if (typeof defaultOrOptions === 'string') {
        return defaultOrOptions;
      }
      if (
        defaultOrOptions &&
        typeof defaultOrOptions === 'object' &&
        'frames' in defaultOrOptions &&
        'interval' in defaultOrOptions
      ) {
        const opts = defaultOrOptions as { frames: number; interval: number };
        return `${key}:${opts.frames}/${opts.interval}`;
      }
      return key;
    },
  }),
}));

const loadComponent = async () => (await import('../components/VideoActions/VideoSummarizeFlow')).default;
const streamableMp4Buffer = new TextEncoder().encode('ftypmoovmdatfree').buffer;

beforeAll(() => {
  global.URL.createObjectURL = vi.fn(() => 'blob:mock-url');
  global.URL.revokeObjectURL = vi.fn();
  File.prototype.arrayBuffer = vi.fn(async function () {
    return streamableMp4Buffer;
  });
});

beforeEach(() => {
  vi.clearAllMocks();
  mockState.search.suggestedTags = ['tag-alpha', 'tag-beta'];
  addSummaryActionMock.mockImplementation((payload) => ({ type: 'summary/addSummary', payload }));
  selectSummaryActionMock.mockImplementation((id: string) => ({ type: 'summary/selectSummary', payload: id }));
  setSelectedSummaryMock.mockImplementation((id: string) => ({ type: 'videoChunk/setSelectedSummary', payload: id }));
  selectFrameSummaryMock.mockImplementation((id: string) => ({ type: 'videoFrame/selectSummary', payload: id }));
  closePromptActionMock.mockImplementation(() => ({ type: 'ui/closePrompt' }));
  setMuxActionMock.mockImplementation((feature: string) => ({ type: 'ui/setMux', payload: feature }));
  videosLoadMock.mockImplementation(() => ({ type: 'videos/load' }));
  axiosMockInstance.get.mockReset();
  axiosMockInstance.post.mockReset();
  axiosMockInstance.get.mockImplementation((url: string) => {
    if (url === `${MOCK_APP_URL}/app/config`) {
      return Promise.resolve({ data: mockSystemConfig });
    }
    if (url.startsWith(`${MOCK_APP_URL}/states/`)) {
      return Promise.resolve({ data: summaryUiState });
    }
    return Promise.resolve({ data: {} });
  });
  axiosMockInstance.post.mockResolvedValue({ data: {} });
});

afterEach(() => {
  cleanup();
});

afterAll(() => {
  vi.unstubAllEnvs();
});

describe('VideoSummarizeFlow integration', () => {
  it('allows a user to configure summary options and review them', async () => {
    const VideoSummarizeFlow = await loadComponent();
    const onClose = vi.fn();
    render(<VideoSummarizeFlow onClose={onClose} />);

    await waitFor(() => expect(axiosMockInstance.get).toHaveBeenCalledWith(`${MOCK_APP_URL}/app/config`));

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    expect(fileInput).toBeTruthy();

    const sampleFile = new File(['sample'], 'sample.mp4', { type: 'video/mp4' });
    fireEvent.change(fileInput, { target: { files: [sampleFile] } });

    const user = userEvent.setup();
    const nextButton = screen.getByRole('button', { name: /Next/i });
    await waitFor(() => expect(nextButton).toBeEnabled());

    await user.click(nextButton);
    await waitFor(() => expect(document.getElementById('summaryname')).toBeTruthy());

    const summaryInput = document.getElementById('summaryname') as HTMLInputElement;
    expect(summaryInput.value).toBe('sample');
    await user.clear(summaryInput);
    await user.type(summaryInput, 'custom-summary');

    const customTagsInput = document.getElementById('videoTags') as HTMLInputElement;
    await user.type(customTagsInput, 'tag-one,tag-two');

    await user.click(screen.getByRole('button', { name: /Next/i }));
    await waitFor(() => expect(screen.getByText(/summaryTitle/i)).toBeInTheDocument());

    expect(screen.getByText('custom-summary')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Back/i })).toBeInTheDocument();
  });

  it('calls onClose and revokes preview when cancel is clicked', async () => {
    const VideoSummarizeFlow = await loadComponent();
    const onClose = vi.fn();
    render(<VideoSummarizeFlow onClose={onClose} />);

    await waitFor(() => expect(axiosMockInstance.get).toHaveBeenCalled());

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const sampleFile = new File(['cancel'], 'cancel.mp4', { type: 'video/mp4' });
    fireEvent.change(fileInput, { target: { files: [sampleFile] } });
    await waitFor(() => expect(global.URL.createObjectURL).toHaveBeenCalledTimes(1));

    const cancelButton = screen.getByRole('button', { name: /cancel/i });
    fireEvent.click(cancelButton);

    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(global.URL.revokeObjectURL).toHaveBeenCalledTimes(1);
    expect(closePromptActionMock).toHaveBeenCalledTimes(1);
    expect(dispatchMock).toHaveBeenCalledWith(expect.objectContaining({ type: 'ui/closePrompt' }));
  });

  it('uploads a video and dispatches summary actions when creating a summary', async () => {
    const VideoSummarizeFlow = await loadComponent();
    const onClose = vi.fn();

    axiosMockInstance.post
      .mockImplementationOnce(() => Promise.resolve({ data: { videoId: 'video-123' } }))
      .mockImplementationOnce(() => Promise.resolve({ data: { stateId: 'state-123' } }));

    render(<VideoSummarizeFlow onClose={onClose} />);

    await waitFor(() => expect(axiosMockInstance.get).toHaveBeenCalledWith(`${MOCK_APP_URL}/app/config`));

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const sampleFile = new File(['workflow'], 'workflow.mp4', { type: 'video/mp4' });
    fireEvent.change(fileInput, { target: { files: [sampleFile] } });

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /Next/i }));
    await waitFor(() => expect(document.getElementById('summaryname')).toBeTruthy());
    await user.click(screen.getByRole('button', { name: /Next/i }));

    await waitFor(() => expect(screen.getByText(/summaryTitle/i)).toBeInTheDocument());

    const createButton = screen.getByRole('button', { name: /CreateSummary/i });
    await user.click(createButton);

    await waitFor(() => expect(axiosMockInstance.post).toHaveBeenCalledTimes(2));
    expect(axiosMockInstance.post.mock.calls[0][0]).toBe(`${MOCK_APP_URL}/videos`);
    expect(axiosMockInstance.post.mock.calls[1][0]).toBe(`${MOCK_APP_URL}/summary`);

    await waitFor(() =>
      expect(addSummaryActionMock).toHaveBeenCalledWith(expect.objectContaining({ stateId: 'state-123' })),
    );
    expect(selectSummaryActionMock).toHaveBeenCalledWith('state-123');
    expect(setSelectedSummaryMock).toHaveBeenCalledWith('state-123');
    expect(selectFrameSummaryMock).toHaveBeenCalledWith('state-123');
    expect(videosLoadMock).toHaveBeenCalled();
    expect(setMuxActionMock).toHaveBeenCalledWith('SUMMARY');
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  });

  it('shows an error message when the upload response is missing a video identifier', async () => {
    const VideoSummarizeFlow = await loadComponent();
    const onClose = vi.fn();
    const consoleErrorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});

    try {
      axiosMockInstance.post.mockImplementationOnce(() => Promise.resolve({ data: {} }));

      render(<VideoSummarizeFlow onClose={onClose} />);

      await waitFor(() => expect(axiosMockInstance.get).toHaveBeenCalledWith(`${MOCK_APP_URL}/app/config`));

      const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
      const sampleFile = new File(['missing'], 'missing-id.mp4', { type: 'video/mp4' });
      fireEvent.change(fileInput, { target: { files: [sampleFile] } });

      const user = userEvent.setup();
      await user.click(screen.getByRole('button', { name: /Next/i }));
      await waitFor(() => expect(document.getElementById('summaryname')).toBeTruthy());
      await user.click(screen.getByRole('button', { name: /Next/i }));

      const createButton = screen.getByRole('button', { name: /CreateSummary/i });
      await user.click(createButton);

      expect(axiosMockInstance.post).toHaveBeenCalledTimes(1);
      expect(addSummaryActionMock).not.toHaveBeenCalled();
      expect(onClose).not.toHaveBeenCalled();
      await waitFor(() =>
        expect(consoleErrorSpy).toHaveBeenCalledWith(
          'Unable to resolve video identifier from upload response:',
          expect.anything(),
        ),
      );
    } finally {
      consoleErrorSpy.mockRestore();
    }
  });

  it('should include produceFinalSummary in the summary pipeline DTO', async () => {
    const VideoSummarizeFlow = await loadComponent();
    const onClose = vi.fn();

    axiosMockInstance.get.mockImplementation((url: string) => {
      if (url.includes('/app/config')) {
        return Promise.resolve({ data: { ...mockSystemConfig, produceFinalSummary: true } });
      }
      return Promise.resolve({ data: {} });
    });

    axiosMockInstance.post
      .mockImplementationOnce(() => Promise.resolve({ data: { videoId: 'video-123' } }))
      .mockImplementationOnce(() => Promise.resolve({ data: { stateId: 'state-123' } }));

    render(<VideoSummarizeFlow onClose={onClose} />);
    await waitFor(() => expect(axiosMockInstance.get).toHaveBeenCalledWith(`${MOCK_APP_URL}/app/config`));

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const sampleFile = new File(['test'], 'test.mp4', { type: 'video/mp4' });
    fireEvent.change(fileInput, { target: { files: [sampleFile] } });

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /Next/i }));
    await waitFor(() => expect(document.getElementById('summaryname')).toBeTruthy());
    await user.click(screen.getByRole('button', { name: /Next/i }));
    await waitFor(() => expect(screen.getByText(/summaryTitle/i)).toBeInTheDocument());

    const createButton = screen.getByRole('button', { name: /CreateSummary/i });
    await user.click(createButton);

    await waitFor(() => expect(axiosMockInstance.post).toHaveBeenCalledTimes(2));
    const summaryPayload = axiosMockInstance.post.mock.calls[1][1];
    expect(summaryPayload).toHaveProperty('produceFinalSummary', true);
  });

  it('should show produceFinalSummary value on review step', async () => {
    const VideoSummarizeFlow = await loadComponent();
    const onClose = vi.fn();

    render(<VideoSummarizeFlow onClose={onClose} />);
    await waitFor(() => expect(axiosMockInstance.get).toHaveBeenCalledWith(`${MOCK_APP_URL}/app/config`));

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const sampleFile = new File(['test'], 'review.mp4', { type: 'video/mp4' });
    fireEvent.change(fileInput, { target: { files: [sampleFile] } });

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /Next/i }));
    await waitFor(() => expect(document.getElementById('summaryname')).toBeTruthy());
    await user.click(screen.getByRole('button', { name: /Next/i }));
    await waitFor(() => expect(screen.getByText(/summaryTitle/i)).toBeInTheDocument());

    const reviewText = screen.getByText(/ProduceFinalSummary/i).closest('div');
    expect(reviewText).toBeTruthy();
    expect(reviewText!.textContent).toContain('yes');
  });
  describe('saved settings and presets', () => {
    const savedValues = {
      chunkDuration: 20,
      samplingFrame: 4,
      frameOverlap: 2,
      evamPipeline: 'pipeline-a',
      produceFinalSummary: true,
      audioEnabled: false,
      audioUseFullTranscriptSummary: false,
    };
    const fasterPreset = {
      id: 'faster',
      name: 'Faster',
      builtIn: true,
      chunkDuration: 30,
      samplingFrame: 4,
      frameOverlap: 0,
      evamPipeline: 'pipeline-b',
    };

    beforeEach(() => {
      axiosMockInstance.get.mockImplementation((url: string) => {
        if (url === `${MOCK_APP_URL}/app/config`) return Promise.resolve({ data: mockSystemConfig });
        if (url === `${MOCK_APP_URL}/app/settings`) {
          return Promise.resolve({
            data: {
              values: savedValues,
              limits: {
                multiFrame: 16,
                chunkDurationMin: 2,
                chunkDurationMax: 600,
                samplingFrameMin: 2,
                searchMaxResultsMax: 20,
                promptMaxLength: 20000,
              },
            },
          });
        }
        if (url === `${MOCK_APP_URL}/app/settings/presets`) return Promise.resolve({ data: [fasterPreset] });
        if (url.startsWith(`${MOCK_APP_URL}/states/`)) return Promise.resolve({ data: summaryUiState });
        return Promise.resolve({ data: {} });
      });
    });

    const openConfigure = async () => {
      const VideoSummarizeFlow = await loadComponent();
      render(<VideoSummarizeFlow onClose={vi.fn()} />);
      await waitFor(() => expect(axiosMockInstance.get).toHaveBeenCalledWith(`${MOCK_APP_URL}/app/settings`));
      const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
      fireEvent.change(fileInput, { target: { files: [new File(['x'], 'seeded.mp4', { type: 'video/mp4' })] } });
      const user = userEvent.setup();
      await user.click(screen.getByRole('button', { name: /Next/i }));
      await waitFor(() => expect(document.getElementById('chunkDuration')).toBeTruthy());
      return user;
    };

    it('seeds the form from saved settings and applies a preset to the run', async () => {
      axiosMockInstance.post
        .mockImplementationOnce(() => Promise.resolve({ data: { videoId: 'video-123' } }))
        .mockImplementationOnce(() => Promise.resolve({ data: { stateId: 'state-123' } }));
      const user = await openConfigure();

      expect((document.getElementById('chunkDuration') as HTMLInputElement).value).toBe('20');
      expect((document.getElementById('overrideMultiFrame') as HTMLInputElement).value).toBe('2');
      expect(screen.getByRole('button', { name: 'summaryPresetDefaults' })).toHaveAttribute('aria-pressed', 'true');

      await user.click(screen.getByRole('button', { name: 'Faster' }));
      expect((document.getElementById('chunkDuration') as HTMLInputElement).value).toBe('30');
      expect(screen.getByRole('button', { name: 'Faster' })).toHaveAttribute('aria-pressed', 'true');

      await user.click(screen.getByRole('button', { name: /Next/i }));
      await user.click(screen.getByRole('button', { name: /CreateSummary/i }));

      await waitFor(() => expect(axiosMockInstance.post).toHaveBeenCalledTimes(2));
      const payload = axiosMockInstance.post.mock.calls[1][1];
      expect(payload.sampling).toEqual({ chunkDuration: 30, samplingFrame: 4, frameOverlap: 0, multiFrame: 4 });
      expect(payload.evam).toEqual({ evamPipeline: 'pipeline-b' });
      // Saved settings turned audio off.
      expect(payload.audio).toBeUndefined();
    });

    it('marks hand-edited values as Custom and blocks Next while they are invalid', async () => {
      await openConfigure();

      fireEvent.change(document.getElementById('sampleFrame') as HTMLInputElement, { target: { value: '15' } });
      expect(screen.getByText('summaryPresetSaveAs')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'summaryPresetDefaults' })).toHaveAttribute('aria-pressed', 'false');
      // 15 frames + 2 overlap exceeds the 16-frame limit.
      expect(screen.getByRole('button', { name: /Next/i })).toBeDisabled();

      fireEvent.change(document.getElementById('sampleFrame') as HTMLInputElement, { target: { value: '14' } });
      expect(screen.getByRole('button', { name: /Next/i })).toBeEnabled();
    });

    it('selects the matching preset instead of a Defaults chip when saved defaults equal it', async () => {
      const balancedPreset = { id: 'balanced', name: 'Balanced', builtIn: true, ...savedValues };
      const getImpl = axiosMockInstance.get.getMockImplementation()!;
      axiosMockInstance.get.mockImplementation((url: string) =>
        url === `${MOCK_APP_URL}/app/settings/presets`
          ? Promise.resolve({ data: [fasterPreset, balancedPreset] })
          : getImpl(url),
      );
      await openConfigure();

      expect(screen.queryByRole('button', { name: 'summaryPresetDefaults' })).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Balanced' })).toHaveAttribute('aria-pressed', 'true');
      expect(screen.getByRole('button', { name: 'Faster' })).toHaveAttribute('aria-pressed', 'false');
    });

    it('re-reads presets each time the hidden dialog opens', async () => {
      const VideoSummarizeFlow = await loadComponent();
      const presetCalls = () =>
        axiosMockInstance.get.mock.calls.filter(([url]) => url === `${MOCK_APP_URL}/app/settings/presets`).length;
      const { rerender } = render(<VideoSummarizeFlow onClose={vi.fn()} open={false} />);
      await waitFor(() => expect(presetCalls()).toBe(1));

      rerender(<VideoSummarizeFlow onClose={vi.fn()} open={true} />);
      await waitFor(() => expect(presetCalls()).toBe(2));
    });
  });
});
