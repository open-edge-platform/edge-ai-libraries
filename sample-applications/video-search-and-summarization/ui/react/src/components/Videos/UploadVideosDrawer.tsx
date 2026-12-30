// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Button, Checkbox, FileUploaderDropContainer, ProgressBar } from '@carbon/react';
import { CheckmarkFilled, Close, Upload, WarningFilled } from '@carbon/icons-react';
import axios from 'axios';
import { FC, useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { FEATURE_SEARCH, FEATURE_SUMMARY } from '../../config';
import { addVideosToSearch, summarizeWithDefaults } from '../../redux/library/libraryThunks';
import { useAppDispatch, useAppSelector } from '../../redux/store';
import { Video } from '../../redux/video/video';
import { toApiError, videoApi } from '../../redux/video/videoApi';
import { videosLoad } from '../../redux/video/videoSlice';
import { FEATURE_STATE } from '../../utils/constant';
import { searchIndexKind } from '../../utils/featureFlags';
import { NotificationSeverity, notify } from '../Notification/notify';
import SidePanel from './SidePanel';
import TagInput from './TagInput';

type FileState = 'waiting' | 'uploading' | 'done' | 'error';

interface QueuedFile {
  key: string;
  file: File;
  state: FileState;
  progress: number;
  error?: string;
  videoId?: string;
}

export interface UploadVideosDrawerProps {
  open: boolean;
  onClose: () => void;
}

const isMp4 = (file: File) => file.name.toLowerCase().endsWith('.mp4') || file.type === 'video/mp4';

const formatSize = (bytes: number) => {
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
  if (bytes >= 1024 ** 2) return `${Math.round(bytes / 1024 ** 2)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
};

const UploadVideosDrawer: FC<UploadVideosDrawerProps> = ({ open, onClose }) => {
  const { t } = useTranslation();
  const dispatch = useAppDispatch();
  const suggestions = useAppSelector((state) => state.search.suggestedTags ?? []);
  const tagsLabelId = useId();
  const afterLabelId = useId();
  // Unified search indexes summary captions, so summarizing is what makes an upload searchable.
  const captionSearch = searchIndexKind() === 'captions';
  const hasSearch = FEATURE_SEARCH === FEATURE_STATE.ON && !captionSearch;
  const hasSummary = FEATURE_SUMMARY === FEATURE_STATE.ON;

  const [files, setFiles] = useState<QueuedFile[]>([]);
  const [tags, setTags] = useState<string[]>([]);
  const [addToSearch, setAddToSearch] = useState(hasSearch);
  const summarizeByDefault = captionSearch && hasSummary;
  const [summarize, setSummarize] = useState(summarizeByDefault);
  const [running, setRunning] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const keyRef = useRef(0);

  useEffect(() => {
    if (open) {
      setFiles([]);
      setTags([]);
      setAddToSearch(hasSearch);
      setSummarize(summarizeByDefault);
    }
  }, [open, hasSearch, summarizeByDefault]);

  const pending = files.filter((file) => file.state === 'waiting');
  const finished = files.length > 0 && pending.length === 0 && !running;

  const patchFile = (key: string, patch: Partial<QueuedFile>) =>
    setFiles((list) => list.map((item) => (item.key === key ? { ...item, ...patch } : item)));

  const addFiles = (incoming: File[]) => {
    const next = incoming.map<QueuedFile>((file) => {
      keyRef.current += 1;
      return isMp4(file)
        ? { key: `f${keyRef.current}`, file, state: 'waiting', progress: 0 }
        : { key: `f${keyRef.current}`, file, state: 'error', progress: 0, error: t('libFileNotMp4') };
    });
    setFiles((list) => [...list, ...next]);
  };

  const start = async () => {
    setRunning(true);
    const uploaded: Video[] = [];
    let failed = 0;
    for (const item of pending) {
      const controller = new AbortController();
      abortRef.current = controller;
      patchFile(item.key, { state: 'uploading', progress: 0 });
      try {
        const { videoId } = await videoApi.upload(
          item.file,
          tags,
          (fraction) => patchFile(item.key, { progress: Math.round(fraction * 100) }),
          controller.signal,
        );
        patchFile(item.key, { state: 'done', progress: 100, videoId });
        uploaded.push({
          videoId,
          name: item.file.name,
          url: '',
          tags,
          createdAt: '',
          updatedAt: '',
        });
      } catch (error) {
        if (axios.isCancel(error)) {
          patchFile(item.key, { state: 'waiting', progress: 0 });
          break;
        }
        failed += 1;
        const apiError = toApiError(error, t('videoUploadError'));
        patchFile(item.key, {
          state: 'error',
          error: apiError.status === 422 ? t('libFileNotStreamable') : apiError.message,
        });
      }
    }
    abortRef.current = null;
    setRunning(false);
    dispatch(videosLoad());

    if (uploaded.length > 0) {
      notify(t('libUploadDone', { count: uploaded.length }), NotificationSeverity.SUCCESS);
    }
    if (failed > 0) {
      notify(t('libUploadSomeFailed'), NotificationSeverity.ERROR);
    }
    if (uploaded.length === 0) return;

    if (hasSearch && addToSearch) {
      const ids = uploaded.map((video) => video.videoId);
      notify(t('libSearchStarted', { count: ids.length }), NotificationSeverity.INFO);
      void dispatch(addVideosToSearch(ids)).then((result) => {
        if (addVideosToSearch.fulfilled.match(result)) {
          reportSearch(
            result.payload.succeeded.length,
            result.payload.failed.map((f) => f.message),
          );
        } else {
          reportSearch(0, [result.payload ?? result.error.message ?? '']);
        }
      });
    }
    if (hasSummary && summarize) {
      const result = await dispatch(summarizeWithDefaults(uploaded));
      if (summarizeWithDefaults.fulfilled.match(result)) {
        reportSummaries(
          result.payload.succeeded.length,
          result.payload.failed.map((f) => f.message),
        );
      } else {
        reportSummaries(0, [result.payload ?? result.error.message ?? '']);
      }
    }
  };

  const reportSearch = (done: number, errors: string[]) => {
    if (done > 0) notify(t('libSearchDone', { count: done }), NotificationSeverity.SUCCESS);
    if (errors.length > 0) {
      notify(t('libSearchFailed', { details: errors.join('; ') }), NotificationSeverity.ERROR, 8000);
    }
  };

  const reportSummaries = (done: number, errors: string[]) => {
    if (done > 0) notify(t('libSummarizeStarted', { count: done }), NotificationSeverity.SUCCESS);
    if (errors.length > 0) {
      notify(t('libSummarizeFailed', { details: errors.join('; ') }), NotificationSeverity.ERROR, 8000);
    }
  };

  const stop = () => abortRef.current?.abort();

  const footer = (
    <>
      {running ? (
        <Button kind='secondary' onClick={stop}>
          {t('cancel')}
        </Button>
      ) : (
        <Button kind='secondary' onClick={onClose}>
          {finished ? t('close') : t('cancel')}
        </Button>
      )}
      <span className='vlib-push' />
      {finished ? (
        <Button kind='primary' onClick={onClose}>
          {t('libDone')}
        </Button>
      ) : (
        <Button
          kind='primary'
          renderIcon={Upload}
          disabled={running || pending.length === 0}
          onClick={() => void start()}
          data-testid='upload-start'
        >
          {t('libUploadN', { count: pending.length })}
        </Button>
      )}
    </>
  );

  return (
    <SidePanel
      open={open}
      title={t('libUploadVideos')}
      subtitle={t('libUploadSubtitle')}
      onClose={onClose}
      locked={running}
      footer={footer}
      testId='upload-videos-drawer'
    >
      <FileUploaderDropContainer
        accept={['.mp4', 'video/mp4']}
        multiple
        labelText={t('libDropVideos')}
        disabled={running}
        onAddFiles={(_event: unknown, { addedFiles }: { addedFiles: File[] }) => addFiles(addedFiles)}
      />

      {files.length > 0 && (
        <ul className='vlib-files' aria-live='polite'>
          {files.map((item) => (
            <li key={item.key} className={`vlib-file${item.state === 'error' ? ' vlib-file--error' : ''}`}>
              {item.state === 'error' && <WarningFilled aria-hidden='true' />}
              <div className='vlib-file__main'>
                <b title={item.file.name}>{item.file.name}</b>
                {item.state === 'uploading' && (
                  <ProgressBar size='small' label={item.file.name} hideLabel value={item.progress} max={100} />
                )}
                <small>
                  {item.state === 'error'
                    ? item.error
                    : `${formatSize(item.file.size)} · ${
                        item.state === 'waiting'
                          ? t('libFileWaiting')
                          : item.state === 'uploading'
                            ? t('libFileUploading', { percent: item.progress })
                            : t('libFileUploaded')
                      }`}
                </small>
              </div>
              {item.state === 'done' ? (
                <CheckmarkFilled className='vlib-file__ok' aria-label={t('libFileUploaded')} />
              ) : (
                item.state !== 'uploading' && (
                  <Button
                    kind='ghost'
                    size='sm'
                    hasIconOnly
                    renderIcon={Close}
                    iconDescription={t('libRemoveFile', { name: item.file.name })}
                    tooltipPosition='left'
                    disabled={running}
                    onClick={() => setFiles((list) => list.filter((curr) => curr.key !== item.key))}
                  />
                )
              )}
            </li>
          ))}
        </ul>
      )}

      <div>
        <span id={tagsLabelId} className='vlib-label'>
          {t('libTagsAllFiles')}
        </span>
        <TagInput
          labelledBy={tagsLabelId}
          value={tags}
          onChange={setTags}
          suggestions={suggestions}
          disabled={running}
        />
      </div>

      {(hasSearch || hasSummary) && (
        <fieldset className='vlib-checks' aria-labelledby={afterLabelId}>
          <span id={afterLabelId} className='vlib-label'>
            {t('libAfterUpload')}
          </span>
          {hasSearch && (
            <Checkbox
              id='vlib-after-search'
              checked={addToSearch}
              disabled={running}
              onChange={(_event, { checked }) => setAddToSearch(checked)}
              labelText={
                <>
                  {t('libActionAddToSearch')}
                  <small>{t('libAfterAddToSearchHint')}</small>
                </>
              }
            />
          )}
          {hasSummary && (
            <Checkbox
              id='vlib-after-summary'
              checked={summarize}
              disabled={running}
              onChange={(_event, { checked }) => setSummarize(checked)}
              labelText={
                <>
                  {t('libActionSummarize')}
                  <small>{t(captionSearch ? 'libAfterSummarizeSearchHint' : 'libAfterSummarizeHint')}</small>
                </>
              }
            />
          )}
        </fieldset>
      )}
    </SidePanel>
  );
};

export default UploadVideosDrawer;
