// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { render, screen, fireEvent, act } from '@testing-library/react';
import { Provider } from 'react-redux';
import { I18nextProvider } from 'react-i18next';
import { describe, it, expect, vi } from 'vitest';
import '@testing-library/jest-dom';
import { configureStore } from '@reduxjs/toolkit';
import { Summary } from '../components/Summaries/Summary';
import { SummarySlice } from '../redux/summary/summarySlice';
import { VideoChunkSlice } from '../redux/summary/videoChunkSlice';
import { VideoFrameSlice } from '../redux/summary/videoFrameSlice';
import { VideoSlice } from '../redux/video/videoSlice';
import i18n from '../utils/i18n';
import { StateActionStatus } from '../redux/summary/summary';
import axios from 'axios';
import { socket } from '../socket';

// Mock socket
vi.mock('../socket', () => ({
  socket: {
    emit: vi.fn(),
    on: vi.fn(),
    off: vi.fn(),
  },
}));

// Mock axios
vi.mock('axios', () => ({
  default: {
    get: vi.fn().mockImplementation((url) => {
      if (url.includes('/app/config')) {
        return Promise.resolve({
          data: {
            multiFrame: 10,
            framePrompt: 'Test frame prompt',
            summaryMapPrompt: 'Test map prompt',
            summaryReducePrompt: 'Test reduce prompt',
            summarySinglePrompt: 'Test single prompt',
            evamPipeline: 'test-pipeline',
            frameOverlap: 5,
            meta: {
              evamPipelines: [
                { value: 'test-pipeline', label: 'Test Pipeline' },
                { value: 'pipeline2', label: 'Pipeline 2' },
              ],
            },
          },
        });
      }

      // Default response for other endpoints
      return Promise.resolve({
        data: {
          multiFrame: 10,
          framePrompt: 'test',
          chunks: [
            { chunkId: '1', duration: { from: 0, to: 30 } },
            { chunkId: '2', duration: { from: 30, to: 60 } },
            { chunkId: '3', duration: { from: 60, to: -1 } },
          ],
          frames: [
            { chunkId: '1', frameId: '1', url: 'f1.jpg', videoTimeStamp: 0 },
            { chunkId: '2', frameId: '2', url: 'f2.jpg', videoTimeStamp: 30 },
            { chunkId: '3', frameId: '3', url: 'f3.jpg', videoTimeStamp: 60 },
          ],
          frameSummaries: [
            { frameId: 1, summary: 'frame 1 summary', status: 'complete' },
            { frameId: 2, summary: 'frame 2 summary', status: 'complete' },
          ],
        },
      });
    }),
  },
}));

// Mock config
vi.mock('../config', () => ({
  APP_URL: 'http://localhost:3000',
  ASSETS_ENDPOINT: 'http://localhost:3000/assets',
  FEATURE_SEARCH: 'ON',
  FEATURE_SUMMARY: 'ON',
  FEATURE_STATE: {
    ON: 'ON',
    OFF: 'OFF',
  },
}));

// Mock Carbon components
vi.mock('@carbon/react', () => ({
  Toggletip: ({ children }: any) => <div data-testid='models-info'>{children}</div>,
  ToggletipButton: ({ children, label }: any) => (
    <button type='button' aria-label={label} data-testid='models-info-button'>
      {children}
    </button>
  ),
  ToggletipContent: ({ children }: any) => <div data-testid='models-info-content'>{children}</div>,
  Button: ({ children, onClick }: any) => <button onClick={onClick}>{children}</button>,
  IconButton: ({ children, onClick }: any) => (
    <button data-testid='icon-button' onClick={onClick}>
      {children}
    </button>
  ),
  Modal: ({ children, open }: any) => (open ? <div data-testid='modal'>{children}</div> : null),
  ModalBody: ({ children }: any) => <div data-testid='modal-body'>{children}</div>,
  Tag: ({ children, type, size }: any) => (
    <span data-testid='tag' data-type={type} data-size={size}>
      {children}
    </span>
  ),
}));

// Mock icons
vi.mock('@carbon/icons-react', () => ({
  Renew: () => <span data-testid='renew-icon'>↻</span>,
  Download: () => <span data-testid='download-icon'>⬇</span>,
  Headphones: () => <span data-testid='headphones-icon'>🎧</span>,
  Add: () => <span data-testid='add-icon'>+</span>,
  Report: () => <span data-testid='report-icon'>R</span>,
  Information: () => <span data-testid='information-icon'>i</span>,
}));

vi.mock('../components/VideoActions/SummarizeModal', () => ({
  default: ({ open }: any) => (open ? <div data-testid='summarize-modal' /> : null),
}));

// Mock child components
vi.mock('../components/Summaries/ChunksContainer', () => ({
  default: () => <div data-testid='chunks-container'>ChunksContainer</div>,
}));

vi.mock('../components/Summaries/StatusTag', () => ({
  default: ({ action, label, count }: any) => (
    <div data-testid='status-tag' data-action={action} data-label={label} data-count={count}>
      {label} {count && `(${count})`}
    </div>
  ),
  statusClassLabel: { COMPLETE: 'complete', IN_PROGRESS: 'inProgress', NA: 'na' },
  statusClassName: { COMPLETE: 'success', IN_PROGRESS: 'warning', NA: 'gray' },
}));

// Mock Markdown
vi.mock('react-markdown', () => ({
  default: ({ children }: any) => <div data-testid='markdown'>{children}</div>,
}));

// Mock systemConfig
const mockSystemConfig = {
  multiFrame: 10,
  framePrompt: 'Test frame prompt',
  summaryMapPrompt: 'Test map prompt',
  summaryReducePrompt: 'Test reduce prompt',
  summarySinglePrompt: 'Test single prompt',
  evamPipeline: 'test-pipeline',
  meta: {
    evamPipelines: [
      { value: 'test-pipeline', name: 'Test Pipeline' },
      { value: 'pipeline-2', name: 'Pipeline 2' },
    ],
  },
};

// Mock getSystemConfig hook
vi.mock('../hooks/systemConfig', () => ({
  useSystemConfig: () => mockSystemConfig,
}));

// Mock utils
vi.mock('../utils/util', () => ({
  processMD: (text: string) => text,
}));

// Mock react-i18next
vi.mock('react-i18next', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-i18next')>();
  return {
    ...actual,
    useTranslation: () => ({
      t: (key: string, params?: any) => {
        if (params) {
          return key.replace(/{{(.*?)}}/g, (_, p1) => params[p1] || p1);
        }
        return key;
      },
    }),
  };
});

// Create mock store
const createMockStore = (initialState: any = {}) => {
  return configureStore({
    reducer: {
      summaries: SummarySlice.reducer,
      videoChunks: VideoChunkSlice.reducer,
      videoFrames: VideoFrameSlice.reducer,
      videos: VideoSlice.reducer,
    },
    preloadedState: {
      summaries: {
        summaries: {},
        selectedSummary: null,
        sidebarSummaries: [],
        ...initialState.summaries,
      },
      videoChunks: {
        chunks: {},
        selectedSummary: null,
        ...initialState.videoChunks,
      },
      videoFrames: {
        frames: {},
        frameSummaries: {},
        selectedSummary: null,
        ...initialState.videoFrames,
      },
      videos: {
        selectedVideo: null,
        videos: [],
        ...initialState.videos,
      },
    },
  });
};

const mockSummary = {
  stateId: 'test-summary-1',
  title: 'Test Summary',
  videoId: 'test-video-1',
  videoPath: '/videos/test.mp4',
  videoSummary: 'This is a test summary content',
  videoSummaryStatus: StateActionStatus.COMPLETE,
  chunksCount: 3, // Add chunksCount for handleSummaryData function
  userInputs: {
    samplingFrame: 10,
    chunkDuration: 30,
  },
  inferenceConfig: {
    llm: {
      device: 'CPU',
      model: 'test-model',
      temperature: 0.5,
    },
    objectDetection: {
      device: 'CPU',
      model: 'yolo-model',
    },
  },
  systemConfig: {
    multiFrame: 10,
    framePrompt: 'Test frame prompt',
    summaryMapPrompt: 'Test map prompt',
    summaryReducePrompt: 'Test reduce prompt',
    summarySinglePrompt: 'Test single prompt',
    evamPipeline: 'test-pipeline',
    meta: {
      evamPipelines: [
        { value: 'test-pipeline', name: 'Test Pipeline' },
        { value: 'pipeline-2', name: 'Pipeline 2' },
      ],
    },
  },
  frameSummaryStatus: {
    complete: 5,
    inProgress: 2,
    na: 0,
    ready: 1,
  },
  chunkingStatus: StateActionStatus.COMPLETE,
};

describe('Summary Component', () => {
  const renderComponent = (summaryData: any = null, extraState: any = {}) => {
    const storeWithData = createMockStore({
      summaries: {
        selectedSummary: summaryData ? 'test-summary-1' : null,
        summaries: summaryData ? { 'test-summary-1': summaryData } : {},
      },
      videos: {
        selectedVideo: null,
        videos:
          summaryData && summaryData.videoId
            ? [
                {
                  id: summaryData.videoId,
                  name: 'test-video.mp4',
                  path: summaryData.videoPath || '/videos/test.mp4',
                  url: `http://localhost/video/${summaryData.videoId}`,
                },
              ]
            : [],
      },
      ...extraState,
    });

    let result: any;
    act(() => {
      result = render(renderTree(storeWithData));
    });
    return { ...result, store: storeWithData };
  };

  const renderTree = (store: any) => (
    <Provider store={store}>
      <I18nextProvider i18n={i18n}>
        <Summary />
      </I18nextProvider>
    </Provider>
  );

  describe('Initial Rendering', () => {
    it('should render "select a summary" message when no summary is selected', () => {
      renderComponent(null);
      // When no summaries are available, the component renders empty content
      // so check that summary content is not present
      expect(screen.queryByTestId('models-info')).not.toBeInTheDocument();
      expect(screen.getByTestId('summary-empty')).toHaveTextContent('summaryEmptyTitle');
    });

    it('prompts to pick a summary when summaries exist but none is selected', () => {
      renderComponent(null, {
        summaries: { summaries: { 'test-summary-1': mockSummary }, selectedSummary: null },
      });
      expect(screen.getByTestId('summary-empty')).toHaveTextContent('summarySelectTitle');
    });

    it('opens the summarize modal from the empty state', () => {
      renderComponent(null);
      expect(screen.queryByTestId('summarize-modal')).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: /CreateSummary/ }));
      expect(screen.getByTestId('summarize-modal')).toBeInTheDocument();
    });

    it('should render summary content when summary is selected', () => {
      renderComponent(mockSummary);
      expect(screen.getByTestId('models-info')).toBeInTheDocument();
      expect(screen.getByTestId('markdown')).toBeInTheDocument();
    });

    it('should render all child components when summary is selected', () => {
      renderComponent(mockSummary);
      expect(screen.getByTestId('chunks-container')).toBeInTheDocument();
      expect(screen.queryByText('FrameSummaries')).not.toBeInTheDocument();
    });
  });

  describe('Video Player', () => {
    it('should render video player with correct source', () => {
      renderComponent(mockSummary);
      const videoElement = document.querySelector('video');
      expect(videoElement).toBeInTheDocument();
      expect(videoElement).toHaveClass('video');
    });

    it('loads the newly selected summary video instead of keeping the first one', () => {
      const other = { ...mockSummary, stateId: 'test-summary-2', title: 'Other', videoId: 'test-video-2' };
      const store = createMockStore({
        summaries: {
          selectedSummary: 'test-summary-1',
          summaries: { 'test-summary-1': mockSummary, 'test-summary-2': other },
        },
        videos: {
          selectedVideo: null,
          videos: [
            { videoId: 'test-video-1', url: 'http://localhost/v1.mp4' },
            { videoId: 'test-video-2', url: 'http://localhost/v2.mp4' },
          ],
        },
      });
      act(() => {
        render(renderTree(store));
      });
      const first = screen.getByTestId('summary-video');
      expect(first).toHaveAttribute('src', 'http://localhost/v1.mp4');

      act(() => {
        store.dispatch(SummarySlice.actions.selectSummary('test-summary-2'));
      });
      const second = screen.getByTestId('summary-video');
      expect(second).toHaveAttribute('src', 'http://localhost/v2.mp4');
      // A fresh element, so the browser discards the previous media.
      expect(second).not.toBe(first);
    });
  });

  describe('Switching summaries', () => {
    it('fetches chunks the newly selected summary missed and joins its room once', async () => {
      const other = { ...mockSummary, stateId: 'test-summary-2', title: 'Other', videoId: 'test-video-2' };
      const store = createMockStore({
        summaries: {
          selectedSummary: 'test-summary-1',
          summaries: { 'test-summary-1': mockSummary, 'test-summary-2': other },
        },
      });
      const get = vi.mocked(axios.get);
      const original = get.getMockImplementation();
      get.mockImplementation((url: string) =>
        url.endsWith('/states/test-summary-2')
          ? Promise.resolve({
              data: {
                stateId: 'test-summary-2',
                title: 'Stale title',
                chunks: [
                  { chunkId: '1', duration: { from: 0, to: 18 } },
                  { chunkId: '2', duration: { from: 18, to: -1 } },
                ],
                frames: [
                  { chunkId: '1', frameId: '1', url: 'f1.jpg', videoTimeStamp: 0 },
                  { chunkId: '2', frameId: '7', url: 'f7.jpg', videoTimeStamp: 18 },
                ],
                frameSummaries: [],
              },
            })
          : original!(url),
      );
      const emit = vi.mocked(socket.emit);
      emit.mockClear();

      try {
        act(() => {
          render(renderTree(store));
        });
        await act(async () => {
          store.dispatch(SummarySlice.actions.selectSummary('test-summary-2'));
        });

        const { videoChunks, videoFrames, summaries } = store.getState();
        const chunkKeys = Object.keys(videoChunks.chunks).filter((key) => key.startsWith('test-summary-2#'));
        expect(chunkKeys).toEqual(['test-summary-2#1', 'test-summary-2#2']);
        expect(videoFrames.frames['test-summary-2#2#7']).toBeDefined();
        // Live status and text stay with the socket events, not the snapshot.
        expect(summaries.summaries['test-summary-2'].title).toBe('Other');

        act(() => {
          store.dispatch(
            SummarySlice.actions.updateSummaryStatus({
              stateId: 'test-summary-2',
              chunkingStatus: StateActionStatus.COMPLETE,
            } as never),
          );
        });
        expect(emit.mock.calls.filter(([event, id]) => event === 'join' && id === 'test-summary-2')).toHaveLength(1);
      } finally {
        get.mockImplementation(original!);
      }
    });
  });

  describe('Models information', () => {
    it('offers the models and pipeline settings behind an information button', () => {
      renderComponent(mockSummary);
      expect(screen.getByTestId('models-info-button')).toHaveAccessibleName('summaryModelsInfo');
      expect(screen.getByTestId('information-icon')).toBeInTheDocument();
      expect(screen.getByTestId('models-info-content')).toHaveTextContent('Frame Captioning');
    });

    it('keeps the hero mounted across re-renders so an open popover stays open', () => {
      const { rerender, store } = renderComponent(mockSummary);
      const button = screen.getByTestId('models-info-button');
      act(() => {
        rerender(renderTree(store));
      });
      expect(screen.getByTestId('models-info-button')).toBe(button);
    });
  });

  describe('Status Tags', () => {
    it('should render status tags for different processing stages', () => {
      renderComponent(mockSummary);
      const statusTags = screen.getAllByTestId('status-tag');
      expect(statusTags.length).toBeGreaterThan(0);
    });
  });

  describe('Summary Content', () => {
    it('should render summary text using Markdown', () => {
      renderComponent(mockSummary);
      expect(screen.getByTestId('markdown')).toBeInTheDocument();
    });

    it('should display Summary header', () => {
      renderComponent(mockSummary);
      expect(screen.getByText('Summary')).toBeInTheDocument();
    });
  });

  describe('Refresh Functionality', () => {
    it('should render refresh button', () => {
      renderComponent(mockSummary);
      expect(screen.getByTestId('icon-button')).toBeInTheDocument();
    });

    it('should handle refresh button click', async () => {
      renderComponent(mockSummary);
      const refreshButtons = screen.getAllByTestId('icon-button');
      const refreshButton = refreshButtons[0]; // Get the first one

      await act(async () => {
        fireEvent.click(refreshButton);
      });

      // Just verify the component is still rendered and axios was called
      expect(screen.getByText('Test Summary')).toBeInTheDocument();
    });
  });

  describe('Error Handling', () => {
    it('should handle missing inference config gracefully', () => {
      const summaryWithoutConfig = { ...mockSummary, inferenceConfig: undefined };
      expect(() => renderComponent(summaryWithoutConfig)).not.toThrow();
    });

    it('should handle empty summary text', () => {
      const summaryWithEmptyText = { ...mockSummary, videoSummary: '' };
      expect(() => renderComponent(summaryWithEmptyText)).not.toThrow();
    });
  });

  describe('Produce Final Summary Flag', () => {
    it('should hide video summary status tag when produceFinalSummary is false', () => {
      const summaryData = {
        ...mockSummary,
        systemConfig: { ...mockSummary.systemConfig, produceFinalSummary: false },
        videoSummaryStatus: StateActionStatus.COMPLETE,
        frameSummaries: {
          'frame-1': {
            frameKey: 'frame-1',
            startFrame: 0,
            endFrame: 10,
            status: 'complete',
            summary: 'chunk 1 summary',
          },
        },
      };
      renderComponent(summaryData);

      const statusTags = screen.getAllByTestId('status-tag');
      const summaryTag = statusTags.find((tag) => tag.getAttribute('data-label') === 'summaryLabel');
      expect(summaryTag).toBeUndefined();

      expect(screen.getByText('chunkSummariesHeading')).toBeInTheDocument();
    });

    it('should render chunk summaries when produceFinalSummary is false and chunks are available', () => {
      const summaryData = {
        ...mockSummary,
        systemConfig: { ...mockSummary.systemConfig, produceFinalSummary: false },
        videoSummaryStatus: StateActionStatus.COMPLETE,
        frameSummaryStatus: { complete: 2, inProgress: 0, na: 0, ready: 0 },
      };
      renderComponent(summaryData, {
        videoFrames: {
          frames: {},
          selectedSummary: 'test-summary-1',
          frameSummaries: {
            'frame-1': {
              frameKey: 'frame-1',
              stateId: 'test-summary-1',
              startFrame: '0',
              endFrame: '10',
              status: StateActionStatus.COMPLETE,
              summary: 'chunk 1 summary',
              frames: [],
            },
            'frame-2': {
              frameKey: 'frame-2',
              stateId: 'test-summary-1',
              startFrame: '10',
              endFrame: '20',
              status: StateActionStatus.COMPLETE,
              summary: 'chunk 2 summary',
              frames: [],
            },
          },
        },
      });

      expect(screen.getAllByText(/chunkLabel/).length).toBeGreaterThan(0);
    });

    it('should show video summary status tag when produceFinalSummary is true (default)', () => {
      renderComponent(mockSummary);

      const statusTags = screen.getAllByTestId('status-tag');
      const summaryTag = statusTags.find((tag) => tag.getAttribute('data-label') === 'summaryLabel');
      expect(summaryTag).toBeDefined();
    });
  });
});
