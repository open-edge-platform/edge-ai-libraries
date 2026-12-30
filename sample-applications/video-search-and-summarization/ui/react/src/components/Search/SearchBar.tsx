// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Close, Image as ImageIcon, RecentlyViewed, Search } from '@carbon/icons-react';
import { Modal, ModalBody } from '@carbon/react';
import { ChangeEvent, FC, FormEvent, useCallback, useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { imageSearchEnabled } from '../../utils/featureFlags';
import { processImageFile } from '../../utils/searchImage';
import { acceptedImageFormats, MAX_IMAGE_SIZE_MB } from '../../utils/constant';
import './SearchEntry.scss';

export const SEARCH_QUERY_MAX_LENGTH = 250;

export interface SearchImage {
  dataUrl: string;
  name: string;
}

export interface SearchDraft {
  text: string;
  setText: (text: string) => void;
  image: SearchImage | null;
  /** Validates and downscales the file; reports a problem through `error`. */
  attachFile: (file: File) => Promise<void>;
  clearImage: () => void;
  /** i18n key of the current problem, if any. */
  error: string | null;
  setError: (error: string | null) => void;
}

/** The text or image the user is about to search with. */
export const useSearchDraft = (initialText = '', initialImage: SearchImage | null = null): SearchDraft => {
  const [text, setTextState] = useState(initialText);
  const [image, setImage] = useState<SearchImage | null>(initialImage);
  const [error, setError] = useState<string | null>(null);

  const setText = useCallback((next: string) => {
    setTextState(next);
    setError(null);
  }, []);

  const attachFile = useCallback(async (file: File) => {
    setError(null);
    try {
      const dataUrl = await processImageFile(file);
      setImage({ dataUrl, name: file.name });
    } catch (errKey) {
      setError(typeof errKey === 'string' ? errKey : 'searchImageDecodeError');
    }
  }, []);

  const clearImage = useCallback(() => {
    setImage(null);
    setError(null);
  }, []);

  return { text, setText, image, attachFile, clearImage, error, setError };
};

export interface RecentSearch {
  queryId: string;
  label: string;
}

export interface SearchBarProps {
  draft: SearchDraft;
  /** Called with a non-empty text or an image; the bar flags an empty query itself. */
  onSubmit: (search: { query?: string; image?: string }) => void;
  /** Past searches offered while the field has focus. */
  recent?: RecentSearch[];
  onRecent?: (queryId: string) => void;
  size?: 'lg' | 'md';
  autoFocus?: boolean;
}

const isEditable = (target: EventTarget | null) =>
  target instanceof HTMLInputElement ||
  target instanceof HTMLTextAreaElement ||
  target instanceof HTMLSelectElement ||
  (target instanceof HTMLElement && target.isContentEditable);

// Carbon keeps closed modals in the DOM, so only a visible one counts as open.
const isModalOpen = () =>
  Array.from(document.querySelectorAll('[role="dialog"][aria-modal="true"]')).some(
    (dialog) => dialog.closest('.cds--modal')?.classList.contains('is-visible') ?? true,
  );

/**
 * The inline search field: a text query or an attached image, submitted with
 * Enter or the Search button. "/" focuses it from anywhere on the page.
 */
export const SearchBar: FC<SearchBarProps> = ({ draft, onSubmit, recent = [], onRecent, size = 'md', autoFocus }) => {
  const { t } = useTranslation();
  const id = useId().replace(/:/g, '');
  const inputRef = useRef<HTMLInputElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const [focused, setFocused] = useState(false);
  const [preview, setPreview] = useState(false);
  const { text, setText, image, attachFile, clearImage, error, setError } = draft;

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== '/' || event.ctrlKey || event.metaKey || event.altKey || isEditable(event.target)) return;
      if (isModalOpen()) return;
      event.preventDefault();
      inputRef.current?.focus();
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, []);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (image) {
      onSubmit({ image: image.dataUrl });
      return;
    }
    const query = text.trim();
    if (!query) {
      setError('searchQueryRequired');
      inputRef.current?.focus();
      return;
    }
    onSubmit({ query });
  };

  const onFile = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    // Allow choosing the same file again after removing it.
    event.target.value = '';
    if (file) await attachFile(file);
  };

  const showRecent = focused && recent.length > 0 && !image;
  const errorId = `${id}-error`;
  const recentId = `${id}-recent`;

  return (
    <div
      className={`vss-sbar-wrap vss-sbar-wrap--${size}`}
      onFocus={() => setFocused(true)}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setFocused(false);
      }}
      onKeyDown={(event) => {
        if (event.key === 'Escape' && showRecent) setFocused(false);
      }}
    >
      <form
        className={`vss-sbar${error ? ' is-invalid' : ''}`}
        role='search'
        aria-label={t('searchBarLabel')}
        onSubmit={submit}
        noValidate
      >
        <Search size={18} aria-hidden='true' className='vss-sbar__icon' />
        {image && (
          <span className='vss-sbar__image' data-testid='search-image-chip'>
            <button
              type='button'
              className='vss-sbar__thumb'
              aria-label={t('searchImagePreview')}
              onClick={() => setPreview(true)}
            >
              <img src={image.dataUrl} alt='' />
            </button>
            <span className='vss-sbar__image-name' title={image.name}>
              {image.name}
            </span>
            <button
              type='button'
              className='vss-ib vss-ib--sm'
              aria-label={t('searchByImageRemove')}
              title={t('searchByImageRemove')}
              onClick={() => {
                clearImage();
                inputRef.current?.focus();
              }}
            >
              <Close size={14} aria-hidden='true' />
            </button>
          </span>
        )}
        <input
          ref={inputRef}
          className='vss-sbar__input'
          type='text'
          autoComplete='off'
          aria-label={t('searchBarInputLabel')}
          aria-invalid={!!error}
          aria-describedby={error ? errorId : undefined}
          aria-controls={showRecent ? recentId : undefined}
          placeholder={image ? t('searchBarImagePlaceholder') : t('searchBarPlaceholder')}
          maxLength={SEARCH_QUERY_MAX_LENGTH}
          value={image ? '' : text}
          disabled={!!image}
          autoFocus={autoFocus}
          onChange={(event) => setText(event.target.value)}
        />
        {!image && (
          <span className='vss-sbar__hint' aria-hidden='true'>
            <kbd>/</kbd> {t('searchBarFocusHint')}
          </span>
        )}
        {imageSearchEnabled && (
          <>
            <span className='vss-sbar__divider' aria-hidden='true' />
            <button
              type='button'
              className='vss-ib'
              aria-label={t('searchBarImageButton')}
              title={t('searchBarImageButton')}
              onClick={() => fileRef.current?.click()}
            >
              <ImageIcon size={18} aria-hidden='true' />
            </button>
            <input
              ref={fileRef}
              type='file'
              hidden
              accept={acceptedImageFormats.join(',')}
              data-testid='search-image-input'
              onChange={onFile}
            />
          </>
        )}
        <button type='submit' className='vss-sbar__submit'>
          <Search size={16} aria-hidden='true' />
          {t('search')}
        </button>
      </form>
      {error && (
        <p className='vss-sbar__error' id={errorId} role='alert'>
          {t(error, { size: MAX_IMAGE_SIZE_MB })}
        </p>
      )}
      {showRecent && (
        <div className='vss-sbar__recent' id={recentId} role='group' aria-label={t('searchRecentTitle')}>
          <h6>{t('searchRecentTitle')}</h6>
          {recent.map((item) => (
            <button
              key={item.queryId}
              type='button'
              onClick={() => {
                setFocused(false);
                onRecent?.(item.queryId);
              }}
            >
              <RecentlyViewed size={15} aria-hidden='true' />
              <span>{item.label}</span>
            </button>
          ))}
        </div>
      )}
      {image && (
        <Modal open={preview} onRequestClose={() => setPreview(false)} modalHeading={image.name} passiveModal>
          <ModalBody>
            <img src={image.dataUrl} alt={t('searchByImage')} className='vss-sbar__preview' />
          </ModalBody>
        </Modal>
      )}
    </div>
  );
};

export default SearchBar;
