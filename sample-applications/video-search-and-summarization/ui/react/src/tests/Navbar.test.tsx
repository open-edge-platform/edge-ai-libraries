// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { render, screen, within } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { Provider } from 'react-redux';
import { I18nextProvider } from 'react-i18next';
import { configureStore } from '@reduxjs/toolkit';
import i18next from 'i18next';
import Navbar from '../components/Navbar/Navbar';
import { SummarySlice } from '../redux/summary/summarySlice';
import { VideoSlice } from '../redux/video/videoSlice';
import { UISlice } from '../redux/ui/ui.slice';
import { SearchSlice } from '../redux/search/searchSlice';

// Create mock i18n instance
const i18n = i18next.createInstance(
  {
    lng: 'en',
    fallbackLng: 'en',
    resources: {
      en: {
        translation: {
          VSSBrand: 'VSSBrand',
          VSearchBrand: 'VSearchBrand',
          VSummBrand: 'VSummBrand',
          CreateVideoEmbedding: 'CreateVideoEmbedding',
          SummarizeVideo: 'SummarizeVideo',
          SearchVideo: 'SearchVideo',
          VideoUpload: 'VideoUpload',
        },
      },
    },
    interpolation: { escapeValue: false },
  },
  () => {},
);

// Mock Carbon components
vi.mock('@carbon/react', () => ({
  Button: ({ children, onClick, kind, disabled }: any) => (
    <button data-testid='carbon-button' onClick={onClick} data-kind={kind} disabled={disabled}>
      {children}
    </button>
  ),
  Modal: ({ children, open }: any) => (
    <div data-testid='carbon-modal' data-open={open}>
      {children}
    </div>
  ),
  ModalFooter: ({ children }: any) => <div data-testid='modal-footer'>{children}</div>,
  ModalBody: ({ children }: any) => <div data-testid='modal-body'>{children}</div>,
  IconButton: ({ children, onClick, label }: any) => (
    <button data-testid='carbon-icon-button' onClick={onClick} aria-label={label}>
      {children}
    </button>
  ),
  TextInput: ({ children, ...props }: any) => (
    <input data-testid='text-input' {...props}>
      {children}
    </input>
  ),
  NumberInput: ({ children, ...props }: any) => (
    <input data-testid='number-input' type='number' {...props}>
      {children}
    </input>
  ),
  Select: ({ children, ...props }: any) => (
    <select data-testid='carbon-select' {...props}>
      {children}
    </select>
  ),
  Accordion: ({ children }: any) => <div data-testid='accordion'>{children}</div>,
  AccordionItem: ({ children, title }: any) => (
    <div data-testid='accordion-item' data-title={title}>
      {children}
    </div>
  ),
  Toggletip: ({ children, autoAlign }: any) => (
    <div data-testid='toggletip' data-auto-align={autoAlign}>
      {children}
    </div>
  ),
  ToggletipButton: ({ children }: any) => <button data-testid='toggletip-button'>{children}</button>,
  ToggletipContent: ({ children }: any) => <div data-testid='toggletip-content'>{children}</div>,
}));

// Mock @carbon/icons-react
vi.mock('@carbon/icons-react', () => ({
  Video: () => <div data-testid='video-icon'>Video Icon</div>,
  Search: () => <div data-testid='search-icon'>Search Icon</div>,
  Close: () => <div data-testid='close-icon'>Close Icon</div>,
}));

// Mock Carbon icons
vi.mock('@carbon/icons-react', () => ({
  Video: () => <div data-testid='video-icon'>Video Icon</div>,
  Information: () => <div data-testid='information-icon'>Information Icon</div>,
  Close: () => <div data-testid='close-icon'>Close Icon</div>,
  Search: () => <div data-testid='search-icon'>Search Icon</div>,
  Asleep: () => <div data-testid='asleep-icon'>Asleep Icon</div>,
  Light: () => <div data-testid='light-icon'>Light Icon</div>,
  SidePanelClose: () => <div data-testid='side-panel-close-icon' />,
  SidePanelOpen: () => <div data-testid='side-panel-open-icon' />,
  RightPanelClose: () => <div data-testid='right-panel-close-icon' />,
  RightPanelOpen: () => <div data-testid='right-panel-open-icon' />,
}));

// Mock components
vi.mock('../Drawer/Drawer.tsx', () => ({
  default: ({ isOpen, close, title, children }: any) => (
    <div data-testid='drawer' data-open={isOpen}>
      <div data-testid='drawer-title'>{title}</div>
      <div data-testid='drawer-content'>{children}</div>
      <button onClick={close} data-testid='drawer-close'>
        Close
      </button>
    </div>
  ),
}));

vi.mock('../Drawer/VideoUpload.tsx', () => ({
  default: ({ closeDrawer, isOpen }: any) => (
    <div data-testid='video-upload' data-open={isOpen}>
      <button onClick={closeDrawer} data-testid='video-upload-close'>
        Close Upload
      </button>
    </div>
  ),
}));

vi.mock('../Drawer/VideoUploadSearch.tsx', () => ({
  VideoUploadSearch: ({ closeDrawer, isOpen }: any) => (
    <div data-testid='video-upload-search' data-open={isOpen}>
      <button onClick={closeDrawer} data-testid='video-upload-search-close'>
        Close Upload Search
      </button>
    </div>
  ),
}));

vi.mock('../components/Modals/PromptInputModal.tsx', () => ({
  default: () => <div data-testid='prompt-input-modal'>Prompt Input Modal</div>,
}));

// Mock hooks
vi.mock('../../hooks/useDisclosure.ts', () => ({
  useDisclosure: () => [false, { open: vi.fn(), close: vi.fn() }],
}));

// Mock config constants
vi.mock('../../config.ts', () => ({
  FEATURE_SEARCH: 'ON',
  FEATURE_SUMMARY: 'ON',
}));

// Mock VideoEmbeddingModal and SummarizeModal
vi.mock('../components/VideoActions/VideoEmbeddingModal', () => ({
  default: ({ open, onClose }: any) =>
    open ? (
      <div data-testid='video-embedding-modal'>
        <button onClick={onClose} data-testid='video-embedding-modal-close'>
          Close Embedding
        </button>
      </div>
    ) : (
      <div data-testid='video-embedding-modal' style={{ display: 'none' }}>
        Hidden Modal
      </div>
    ),
}));

vi.mock('../components/VideoActions/SummarizeModal', () => ({
  default: ({ open, onClose }: any) =>
    open ? (
      <div data-testid='summarize-modal'>
        <button onClick={onClose} data-testid='summarize-modal-close'>
          Close Summarize
        </button>
      </div>
    ) : (
      <div data-testid='summarize-modal' style={{ display: 'none' }}>
        Hidden Modal
      </div>
    ),
}));

// Mock constants
vi.mock('../../utils/constant.ts', () => ({
  FEATURE_STATE: {
    ON: 'ON',
    OFF: 'OFF',
  },
}));

// Mock video slice action
vi.mock('../../redux/video/videoSlice.ts', () => ({
  ...vi.importActual('../../redux/video/videoSlice.ts'),
  videosLoad: vi.fn(() => ({ type: 'videos/load' })),
}));

// Mock search slice actions
vi.mock('../../redux/search/searchSlice.ts', () => ({
  ...vi.importActual('../../redux/search/searchSlice.ts'),
  LoadTags: vi.fn(() => ({ type: 'search/LoadTags' })),
  SearchSlice: {
    reducer: vi.fn(),
  },
}));

// Mock UI slice actions
vi.mock('../../redux/ui/ui.slice.ts', () => ({
  ...vi.importActual('../../redux/ui/ui.slice.ts'),
  UIActions: {
    setMux: vi.fn(() => ({ type: 'ui/setMux' })),
  },
  UISlice: {
    reducer: vi.fn(),
  },
}));

const createTestStore = () => {
  return configureStore({
    reducer: {
      summary: SummarySlice.reducer,
      videos: VideoSlice.reducer,
      ui: UISlice.reducer,
      search: SearchSlice.reducer,
    },
  });
};

const renderWithProviders = (store = createTestStore()) => {
  return render(
    <Provider store={store}>
      <I18nextProvider i18n={i18n}>
        <Navbar />
      </I18nextProvider>
    </Provider>,
  );
};

describe('Navbar', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('should render without crashing', () => {
    expect(() => renderWithProviders()).not.toThrow();
  });

  it('should have proper component structure with buttons', () => {
    renderWithProviders();

    const buttons = screen.getAllByTestId('carbon-button');
    expect(buttons.length).toBeGreaterThan(0);
  });

  it('no longer offers a separate search button; search lives on its own page', () => {
    renderWithProviders();
    expect(screen.queryByText('SearchVideo')).not.toBeInTheDocument();
  });

  it('shows the current page as the title', () => {
    renderWithProviders();
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('navSummaries');
  });

  it('should render the main action button', () => {
    renderWithProviders();
    expect(screen.getByText('SummarizeVideo')).toBeInTheDocument();
  });

  it('keeps the create action as the only primary button', () => {
    renderWithProviders();
    const header = within(screen.getByTestId('app-header'));
    const primary = header.getAllByTestId('carbon-button').filter((b) => b.dataset.kind === 'primary');
    expect(primary.map((b) => b.textContent)).toEqual(['SummarizeVideo']);
  });
});
