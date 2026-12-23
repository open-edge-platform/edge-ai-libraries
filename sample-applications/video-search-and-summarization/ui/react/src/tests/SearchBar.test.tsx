// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import '@testing-library/jest-dom/vitest';
import { I18nextProvider } from 'react-i18next';
import { FC } from 'react';

// Image search needs FEATURE_SEARCH on and a non-unified mux; the test env
// defaults hide it.
vi.mock('../config', () => ({
  APP_URL: 'http://localhost/manager',
  ASSETS_ENDPOINT: 'http://localhost/assets',
  SOCKET_APPEND: '',
  FEATURE_SUMMARY: 'FEATURE_OFF',
  FEATURE_SEARCH: 'FEATURE_ON',
  FEATURE_MUX: 'ATOMIC',
  FEATURE_CAMERA_CONFIG: 'FEATURE_OFF',
  NVR_API_BASE: '',
}));

import SearchBar, { SearchBarProps, useSearchDraft } from '../components/Search/SearchBar';
import { MAX_IMAGE_SIZE_MB } from '../utils/constant';
import i18n from '../utils/i18n';

const Harness: FC<Omit<SearchBarProps, 'draft'>> = (props) => {
  const draft = useSearchDraft();
  return <SearchBar draft={draft} {...props} />;
};

const renderBar = (props: Partial<Omit<SearchBarProps, 'draft'>> = {}) => {
  const onSubmit = vi.fn();
  const view = render(
    <I18nextProvider i18n={i18n}>
      <Harness onSubmit={onSubmit} {...props} />
    </I18nextProvider>,
  );
  return { ...view, onSubmit };
};

const queryInput = () => screen.getByRole('textbox', { name: 'Search query' });
const fileInput = () => screen.getByTestId('search-image-input') as HTMLInputElement;
const submit = () => fireEvent.click(screen.getByRole('button', { name: 'Search' }));

const makeFile = (name: string, type: string, sizeBytes?: number) => {
  const file = new File(['image-bytes'], name, { type });
  if (sizeBytes != null) Object.defineProperty(file, 'size', { value: sizeBytes });
  return file;
};

describe('SearchBar', () => {
  beforeEach(() => {
    // jsdom has no canvas backend and never fires Image load; stub what
    // processImageFile uses.
    (URL as unknown as { createObjectURL: unknown }).createObjectURL = vi.fn(() => 'blob:mock');
    (URL as unknown as { revokeObjectURL: unknown }).revokeObjectURL = vi.fn();
    HTMLCanvasElement.prototype.getContext = vi.fn(() => ({
      drawImage: vi.fn(),
    })) as unknown as HTMLCanvasElement['getContext'];
    HTMLCanvasElement.prototype.toDataURL = vi.fn(() => 'data:image/jpeg;base64,QUJD');
    vi.stubGlobal(
      'Image',
      class {
        onload: (() => void) | null = null;
        onerror: (() => void) | null = null;
        width = 120;
        height = 90;
        set src(_value: string) {
          setTimeout(() => this.onload?.(), 0);
        }
      },
    );
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('submits the trimmed text on Enter', () => {
    const { onSubmit } = renderBar();
    fireEvent.change(queryInput(), { target: { value: '  red car  ' } });
    fireEvent.submit(queryInput().closest('form')!);
    expect(onSubmit).toHaveBeenCalledWith({ query: 'red car' });
  });

  it('flags an empty query instead of submitting', () => {
    const { onSubmit } = renderBar();
    fireEvent.change(queryInput(), { target: { value: '   ' } });
    submit();
    expect(onSubmit).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent('Enter a search query to continue.');
    expect(queryInput()).toHaveAttribute('aria-invalid', 'true');

    fireEvent.change(queryInput(), { target: { value: 'truck' } });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('focuses the field when "/" is pressed outside an input', () => {
    renderBar();
    expect(queryInput()).not.toHaveFocus();
    fireEvent.keyDown(document.body, { key: '/' });
    expect(queryInput()).toHaveFocus();
  });

  it('ignores "/" only while a modal is actually open', () => {
    renderBar();
    const modal = document.createElement('div');
    modal.className = 'cds--modal';
    modal.innerHTML = '<div role="dialog" aria-modal="true"></div>';
    document.body.appendChild(modal);

    // Closed Carbon modals stay in the DOM.
    fireEvent.keyDown(document.body, { key: '/' });
    expect(queryInput()).toHaveFocus();

    queryInput().blur();
    modal.classList.add('is-visible');
    fireEvent.keyDown(document.body, { key: '/' });
    expect(queryInput()).not.toHaveFocus();
    modal.remove();
  });

  it('offers recent searches while focused and opens the chosen one', () => {
    const onRecent = vi.fn();
    renderBar({ recent: [{ queryId: 'q1', label: 'forklift' }], onRecent });
    expect(screen.queryByText('forklift')).not.toBeInTheDocument();

    fireEvent.focus(queryInput());
    fireEvent.click(screen.getByRole('button', { name: 'forklift' }));
    expect(onRecent).toHaveBeenCalledWith('q1');
  });

  it('rejects an unsupported file type', async () => {
    renderBar();
    fireEvent.change(fileInput(), { target: { files: [makeFile('notes.txt', 'text/plain')] } });
    expect(await screen.findByRole('alert')).toHaveTextContent('Unsupported image type. Use JPG, PNG, or WEBP.');
    expect(screen.queryByTestId('search-image-chip')).not.toBeInTheDocument();
  });

  it('rejects an oversized image', async () => {
    renderBar();
    fireEvent.change(fileInput(), {
      target: { files: [makeFile('big.png', 'image/png', (MAX_IMAGE_SIZE_MB + 1) * 1024 * 1024)] },
    });
    expect(await screen.findByRole('alert')).toHaveTextContent(
      `Image is too large. Maximum size is ${MAX_IMAGE_SIZE_MB} MB.`,
    );
  });

  it('reports an error when canvas encoding fails', async () => {
    HTMLCanvasElement.prototype.toDataURL = vi.fn(() => {
      throw new Error('Canvas encoding failed');
    });
    renderBar();
    fireEvent.change(fileInput(), { target: { files: [makeFile('frame.png', 'image/png')] } });
    await waitFor(() => expect(screen.getByRole('alert')).toBeInTheDocument());
    expect(screen.queryByTestId('search-image-chip')).not.toBeInTheDocument();
  });

  it('searches with an attached image and lets it be removed', async () => {
    const { onSubmit } = renderBar();
    fireEvent.change(fileInput(), { target: { files: [makeFile('frame.webp', 'image/webp')] } });

    const chip = await screen.findByTestId('search-image-chip');
    expect(chip).toHaveTextContent('frame.webp');
    expect(queryInput()).toBeDisabled();
    // The file input is cleared so the same file can be picked again.
    expect(fileInput().value).toBe('');

    submit();
    expect(onSubmit).toHaveBeenCalledWith({ image: 'data:image/jpeg;base64,QUJD' });

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Remove image' }));
    });
    expect(screen.queryByTestId('search-image-chip')).not.toBeInTheDocument();
    expect(queryInput()).toBeEnabled();
  });
});
