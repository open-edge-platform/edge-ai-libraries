// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Fragment, useState, useRef, useEffect, useCallback, useMemo } from 'react';
import { Button, ModalBody, ModalFooter, MultiSelect, ProgressBar, TextInput } from '@carbon/react';
import { ArrowRight, Checkmark, Search, Time } from '@carbon/icons-react';
import { useTranslation } from 'react-i18next';
import { useAppSelector, useAppDispatch } from '../../redux/store';
import { LoadTags, SearchSelector } from '../../redux/search/searchSlice';
import { videosLoad, videosSelector } from '../../redux/video/videoSlice';
import { Video } from '../../redux/video/video';
import axios from 'axios';
import type { AxiosProgressEvent } from 'axios';
import { APP_URL, ASSETS_ENDPOINT } from '../../config';
import { NotificationSeverity, notify } from '../Notification/notify';
import { getSafePreviewVideoUrl } from '../../utils/util';
import { videoDisplayName } from '../Videos/videoLibrary';
import VideoThumb from '../Videos/VideoThumb';
import { mergeTagInputs } from '../../utils/tags';
import '../Videos/Videos.scss';
import './SummarizeFlow.scss';

const RECENT_VIDEO_COUNT = 12;

const formatBytes = (bytes: number) =>
  bytes >= 1024 * 1024 * 1024
    ? `${(bytes / (1024 * 1024 * 1024)).toFixed(1)} GB`
    : `${Math.max(1, Math.round(bytes / (1024 * 1024)))} MB`;

export interface VideoEmbeddingFlowProps {
  onClose?: () => void;
  /** False while the dialog is closed; the flow stays mounted to keep its draft. */
  open?: boolean;
}

type VideoUploadPayload = {
  tags?: string;
};

interface BatchSubmitResponse {
  job_id: string;
  accepted: number;
  status?: string;
  message?: string;
}

interface BatchItemResult {
  identifier: string;
  video_id?: string;
  status: string;
  message?: string;
  embeddings_count?: number;
}

interface BatchJobStatus {
  job_id: string;
  state: string;
  total: number;
  completed: number;
  failed: number;
  items: BatchItemResult[];
}

// How often to poll a batch embeddings job for progress.
const BATCH_POLL_INTERVAL_MS = 2000;

const existingVideoName = videoDisplayName;

// Tags merge into each video's own tags, so only prefill the ones every picked
// video already has; anything else would spread one video's tags to the rest.
const sharedTags = (videos: Video[]): string[] => {
  if (videos.length === 0) return [];
  const [first, ...rest] = videos;
  return (first.tags ?? []).filter((tag) => rest.every((video) => video.tags?.includes(tag)));
};

export default function VideoEmbeddingFlow({ onClose, open = true }: VideoEmbeddingFlowProps) {
  const { t } = useTranslation();
  const dispatch = useAppDispatch();

  // API endpoints
  const videoUploadAPi = `${APP_URL}/videos`;

  // Get videos from Redux store
  const { videos } = useAppSelector(videosSelector);

  const [recentFilter, setRecentFilter] = useState('');
  const recentVideos = useMemo(() => {
    const needle = recentFilter.trim().toLowerCase();
    return [...videos]
      .sort((a, b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime())
      .filter((video) => !needle || videoDisplayName(video).toLowerCase().includes(needle))
      .slice(0, RECENT_VIDEO_COUNT);
  }, [videos, recentFilter]);

  // State
  const [step, setStep] = useState(0);
  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState<boolean>(false);
  const [uploadProgress, setUploadProgress] = useState<number>(0);
  const [processing, setProcessing] = useState<boolean>(false);
  const [progressText, setProgressText] = useState<string>('');
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [selectedExistingVideos, setSelectedExistingVideos] = useState<Video[]>([]);
  const [formatError, setFormatError] = useState<string | null>(null);
  const [videoTags, setVideoTags] = useState<string | null>('');
  const [selectedTags, setSelectedTags] = useState<string[]>([]);
  const [videoPreviewUrl, setVideoPreviewUrl] = useState<string | null>(null);
  const [uploadErrorMessage, setUploadErrorMessage] = useState<string | null>(null);

  // Refs
  const fileInputRef = useRef<HTMLInputElement>(null);
  const videoPreviewUrlRef = useRef<string | null>(null);

  // The first selected file drives the single-video preview and name displays.
  const primaryFile = selectedFiles.length > 0 ? selectedFiles[0] : null;
  // Likewise, the first picked recent upload drives the preview.
  const primaryExistingVideo = selectedExistingVideos[0] ?? null;
  const hasSelection = selectedFiles.length > 0 || selectedExistingVideos.length > 0;

  // Get suggested tags from Redux store
  const { suggestedTags } = useAppSelector(SearchSelector);

  const displayFileName = useMemo(() => {
    if (primaryExistingVideo) {
      const name = existingVideoName(primaryExistingVideo);
      return name.toLowerCase().endsWith('.mp4') ? name.slice(0, -4) : name;
    }
    if (!primaryFile) return '';
    const originalName = primaryFile.name;
    return originalName.toLowerCase().endsWith('.mp4') ? originalName.slice(0, -4) : originalName;
  }, [primaryFile, primaryExistingVideo]);

  const safeVideoPreviewUrl = useMemo(
    () => getSafePreviewVideoUrl(videoPreviewUrl, ASSETS_ENDPOINT),
    [videoPreviewUrl],
  );
  const buildSafeAssetVideoUrl = useCallback((video: Video): string | null => {
    const bucket = video.dataStore?.bucket?.trim();
    const objectPath = video.url?.trim();

    if (!bucket || !objectPath) {
      return null;
    }

    if (!/^[a-zA-Z0-9._-]+$/.test(bucket)) {
      return null;
    }

    const encodedPath = objectPath
      .split('/')
      .filter(Boolean)
      .map((segment) => encodeURIComponent(segment))
      .join('/');

    if (!encodedPath) {
      return null;
    }

    const base = ASSETS_ENDPOINT.replace(/\/$/, '');
    const assetVideoUrl = `${base}/${bucket}/${encodedPath}`;
    return getSafePreviewVideoUrl(assetVideoUrl, ASSETS_ENDPOINT);
  }, []);

  const resetForm = useCallback(() => {
    // Clean up video preview URL first
    if (videoPreviewUrlRef.current) {
      URL.revokeObjectURL(videoPreviewUrlRef.current);
      videoPreviewUrlRef.current = null;
    }
    setVideoPreviewUrl(null);
    setSelectedFiles([]);
    setSelectedExistingVideos([]);
    setFormatError(null);
    setVideoTags('');
    setSelectedTags([]);
    setProgressText('');
    setUploadProgress(0);
    setUploading(false);
    setProcessing(false);
    setUploadErrorMessage(null);
    setStep(0);
    if (fileInputRef.current) {
      fileInputRef.current.value = '';
    }
    // Load videos list for the selector
    dispatch(videosLoad());
  }, [dispatch]);

  const clearErrorState = useCallback(() => {
    setUploadErrorMessage(null);
    setUploadProgress(0);
    setProgressText('');
  }, []);

  useEffect(() => {
    resetForm();
  }, [resetForm]);

  useEffect(() => {
    if (step !== 2) {
      clearErrorState();
    }
  }, [step, clearErrorState]);

  useEffect(() => {
    return () => {
      if (videoPreviewUrlRef.current) {
        URL.revokeObjectURL(videoPreviewUrlRef.current);
      }
    };
  }, []);

  const timelineSteps = useMemo(() => [t('summaryStepSelect'), t('indexStepTags'), t('ReviewAndCreate')], [t]);

  const findAtom = (buffer: Uint8Array, atomType: string): number => {
    const atomBytes = new TextEncoder().encode(atomType);
    for (let i = 0; i < buffer.length - 4; i++) {
      if (
        buffer[i] === atomBytes[0] &&
        buffer[i + 1] === atomBytes[1] &&
        buffer[i + 2] === atomBytes[2] &&
        buffer[i + 3] === atomBytes[3]
      ) {
        return i;
      }
    }
    return -1;
  };

  const isStreamable = async (file: File): Promise<boolean> => {
    try {
      const arrayBuffer = await file.arrayBuffer();
      const buffer = new Uint8Array(arrayBuffer);

      const moovIndex = findAtom(buffer, 'moov');
      const mdatIndex = findAtom(buffer, 'mdat');

      // If either atom is missing, treat as not streamable
      if (moovIndex === -1 || mdatIndex === -1) return false;

      return moovIndex < mdatIndex;
    } catch (error) {
      console.error('Error checking streamability:', error);
      return false;
    }
  };

  const handleFileSelect = async (files: FileList | null) => {
    if (!files || files.length === 0) {
      return;
    }

    const incoming = Array.from(files);
    const validFiles: File[] = [];
    const invalidFormat: string[] = [];
    const notStreamable: string[] = [];

    for (const file of incoming) {
      const fileName = file.name.toLowerCase();
      const fileType = file.type;

      // Validate file format
      if (!fileName.endsWith('.mp4') && fileType !== 'video/mp4') {
        invalidFormat.push(file.name);
        continue;
      }

      // Check if MP4 is streamable
      try {
        const streamable = await isStreamable(file);
        if (!streamable) {
          notStreamable.push(file.name);
          continue;
        }
      } catch (error) {
        console.error('Error checking streamability:', error);
      }

      validFiles.push(file);
    }

    // No usable files: preserve the single-file error semantics.
    if (validFiles.length === 0) {
      setFormatError(notStreamable.length > 0 ? t('OnlyStreamableMp4') : t('invalidVideoFormat'));
      setSelectedFiles([]);
      if (videoPreviewUrlRef.current) {
        URL.revokeObjectURL(videoPreviewUrlRef.current);
        videoPreviewUrlRef.current = null;
      }
      setVideoPreviewUrl(null);
      if (fileInputRef.current) {
        fileInputRef.current.value = '';
      }
      return;
    }

    // Some files were valid; surface a non-blocking notice for any skipped ones.
    const skipped = [...invalidFormat, ...notStreamable];
    if (skipped.length > 0) {
      setFormatError(`${t('skippedFiles')}: ${skipped.join(', ')}`);
    } else {
      setFormatError(null);
    }

    // Clean up previous preview URL if exists
    if (videoPreviewUrlRef.current) {
      URL.revokeObjectURL(videoPreviewUrlRef.current);
      videoPreviewUrlRef.current = null;
    }

    setSelectedFiles(validFiles);
    // Clear existing video selection when new files are selected
    setSelectedExistingVideos([]);
    // Preview the first selected file.
    const previewUrl = URL.createObjectURL(validFiles[0]);
    videoPreviewUrlRef.current = previewUrl;
    setVideoPreviewUrl(previewUrl);
  };

  // Clicking a recent upload toggles it in or out of the selection.
  const handleToggleExistingVideo = (video: Video) => {
    if (videoPreviewUrlRef.current) {
      URL.revokeObjectURL(videoPreviewUrlRef.current);
      videoPreviewUrlRef.current = null;
    }
    setSelectedFiles([]);
    if (fileInputRef.current) {
      fileInputRef.current.value = '';
    }
    setFormatError(null);
    const alreadySelected = selectedExistingVideos.some((v) => v.videoId === video.videoId);
    const next = alreadySelected
      ? selectedExistingVideos.filter((v) => v.videoId !== video.videoId)
      : [...selectedExistingVideos, video];
    setSelectedExistingVideos(next);
    setVideoPreviewUrl(next.length > 0 ? buildSafeAssetVideoUrl(next[0]) : null);
    setSelectedTags(sharedTags(next));
  };

  const clearExistingSelection = () => {
    setSelectedExistingVideos([]);
    setVideoPreviewUrl(null);
    setSelectedTags([]);
  };

  const uploadVideo = async (file: File, videoData: VideoUploadPayload) => {
    const formData = new FormData();

    formData.append('video', file);

    if (videoData.tags) {
      formData.append('tags', videoData.tags);
    }

    try {
      return await axios.post<{ videoId?: string }>(videoUploadAPi, formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
        onUploadProgress: (event: AxiosProgressEvent) => {
          setUploadProgress((event.progress ?? 0) * 100);
        },
      });
    } catch (error) {
      if (axios.isAxiosError(error)) {
        throw new Error(`Video upload failed: ${error.response?.data?.message || error.message}`);
      }
      throw error;
    }
  };

  // Add an existing video again as a new video (new id, same name), so it gets
  // its own embeddings exactly like a fresh upload of the same file.
  const copyVideo = async (videoId: string, tags?: string) => {
    const api = [videoUploadAPi, encodeURIComponent(videoId), 'copy'].join('/');
    const body = tags && tags.trim().length > 0 ? { tags } : undefined;
    const res = await axios.post<{ videoId?: string }>(api, body);
    if (!res.data?.videoId) {
      throw new Error(t('serverError'));
    }
    return res.data.videoId;
  };

  const triggerEmbeddings = async (videoId: string, tags?: string) => {
    const api = [videoUploadAPi, 'search-embeddings', videoId].join('/');
    const body = tags && tags.trim().length > 0 ? { tags } : undefined;
    try {
      const res = await axios.post<{ status: string; message: string }>(api, body);
      return res.data;
    } catch (error) {
      if (axios.isAxiosError(error)) {
        const responseMessage = error.response?.data?.message;
        const status = error.response?.status;
        const timeoutHit =
          error.code === 'ECONNABORTED' ||
          status === 408 ||
          status === 504 ||
          /timeout/i.test(responseMessage || error.message || '');

        if (timeoutHit) {
          throw new Error(t('timeoutError'));
        }

        throw new Error(responseMessage || error.message);
      }
      throw error;
    }
  };

  const resolveErrorMessage = (error: unknown): string => {
    if (axios.isAxiosError(error)) {
      const responseMessage = error.response?.data?.message;
      const status = error.response?.status;
      const timeoutHit =
        error.code === 'ECONNABORTED' ||
        status === 408 ||
        status === 504 ||
        /timeout/i.test(responseMessage || error.message || '');

      if (timeoutHit) {
        return t('timeoutError');
      }
      if (responseMessage) {
        return responseMessage;
      }
      if (error.message) {
        return error.message;
      }
    } else if (error instanceof Error) {
      return error.message;
    }
    return t('videoUploadError');
  };

  // Submit one batch embeddings job for several already-uploaded videos.
  const submitBatchEmbeddings = async (videoIds: string[], tags?: string): Promise<BatchSubmitResponse> => {
    const api = [videoUploadAPi, 'search-embeddings-batch'].join('/');
    const body: { videoIds: string[]; tags?: string } = { videoIds };
    if (tags && tags.trim().length > 0) {
      body.tags = tags;
    }
    try {
      const res = await axios.post<BatchSubmitResponse>(api, body);
      return res.data;
    } catch (error) {
      throw new Error(resolveErrorMessage(error));
    }
  };

  // Poll a batch job until it reaches a terminal state, surfacing progress.
  const pollBatchJob = async (jobId: string): Promise<BatchJobStatus> => {
    const api = [videoUploadAPi, 'search-embeddings-jobs', jobId].join('/');
    const terminalStates = ['completed', 'completed_with_errors', 'failed', 'cancelled'];

    for (;;) {
      let status: BatchJobStatus;
      try {
        const res = await axios.get<BatchJobStatus>(api);
        status = res.data;
      } catch (error) {
        throw new Error(resolveErrorMessage(error));
      }

      const total = status.total || 0;
      const done = (status.completed || 0) + (status.failed || 0);
      setProgressText(`${t('CreatingEmbeddings')} (${done}/${total})`);

      if (terminalStates.includes(status.state)) {
        return status;
      }

      await new Promise((resolve) => setTimeout(resolve, BATCH_POLL_INTERVAL_MS));
    }
  };

  const buildVideoData = (): VideoUploadPayload => {
    const videoData: VideoUploadPayload = {};
    const tags = mergeTagInputs(videoTags, selectedTags);

    if (tags.length > 0) {
      videoData.tags = tags.join(',');
    }

    return videoData;
  };

  const createEmbeddingForExistingVideo = async (video: Video, videoData: VideoUploadPayload) => {
    setUploadErrorMessage(null);
    try {
      setProcessing(true);
      setProgressText(t('copyingVideo'));

      const copiedVideoId = await copyVideo(video.videoId, videoData.tags);
      dispatch(videosLoad());

      setProgressText(t('CreatingEmbeddings'));
      const embeddingRes = await triggerEmbeddings(copiedVideoId, videoData.tags);

      if (embeddingRes.status === 'success') {
        setProgressText(t('allDone'));
        setProcessing(false);
        dispatch(videosLoad());
        dispatch(LoadTags());
        resetForm();
        notify(t('CreatingEmbeddings') + ' ' + t('success'), NotificationSeverity.SUCCESS);
        if (onClose) {
          onClose();
        }
      } else {
        throw new Error(embeddingRes.message || t('unknownError'));
      }
    } catch (error: unknown) {
      console.error('Video upload/processing error:', error);
      setProcessing(false);
      const errorMessage = resolveErrorMessage(error);
      setUploadErrorMessage(errorMessage);
      notify(errorMessage, NotificationSeverity.ERROR);
      setProgressText('');
    }
  };

  // Single file: keep the synchronous upload + embed path for immediate feedback.
  // Multiple files: upload every file, then submit ONE batch embeddings job and
  // poll it to completion (true batch, not sequential per-file embedding).
  const createEmbeddingsForFiles = async (videoData: VideoUploadPayload) => {
    const files = [...selectedFiles];

    if (files.length === 1) {
      await createEmbeddingForSingleFile(files[0], videoData);
      return;
    }

    await createEmbeddingsForFilesBatch(files, videoData);
  };

  const createEmbeddingForSingleFile = async (file: File, videoData: VideoUploadPayload) => {
    setUploadErrorMessage(null);
    try {
      setUploadProgress(0);
      setProcessing(false);
      setUploading(true);
      setProgressText(t('uploadingVideo'));

      const videoRes = await uploadVideo(file, videoData);
      dispatch(videosLoad());

      if (!videoRes.data.videoId) {
        throw new Error(t('serverError'));
      }

      setUploading(false);
      setProcessing(true);
      setProgressText(t('CreatingEmbeddings'));

      const embeddingRes = await triggerEmbeddings(videoRes.data.videoId, videoData.tags);
      if (embeddingRes.status !== 'success') {
        throw new Error(embeddingRes.message || t('unknownError'));
      }

      setUploading(false);
      setProcessing(false);
      setProgressText('');
      dispatch(videosLoad());
      dispatch(LoadTags());
      resetForm();
      notify(t('CreatingEmbeddings') + ' ' + t('success'), NotificationSeverity.SUCCESS);
      if (onClose) {
        onClose();
      }
    } catch (error: unknown) {
      console.error('Video upload/processing error:', error);
      setUploading(false);
      setProcessing(false);
      setProgressText('');
      const errorMessage = resolveErrorMessage(error);
      setUploadErrorMessage(errorMessage);
      notify(errorMessage, NotificationSeverity.ERROR);
    }
  };

  // Upload every selected file (isolating per-file upload failures), then embed
  // all successfully-uploaded videos through a single async batch job.
  const createEmbeddingsForFilesBatch = async (files: File[], videoData: VideoUploadPayload) => {
    const total = files.length;
    const uploadFailures: string[] = [];
    const uploadedVideoIds: string[] = [];

    setUploadErrorMessage(null);
    setUploading(true);
    setProcessing(false);

    // Phase 1: upload all files.
    for (let index = 0; index < total; index += 1) {
      const file = files[index];
      try {
        setUploadProgress(0);
        setProgressText(`${t('uploadingVideo')} (${index + 1}/${total})`);
        const videoRes = await uploadVideo(file, videoData);
        if (!videoRes.data.videoId) {
          throw new Error(t('serverError'));
        }
        uploadedVideoIds.push(videoRes.data.videoId);
      } catch (error: unknown) {
        console.error('Video upload error:', error);
        uploadFailures.push(`${file.name}: ${resolveErrorMessage(error)}`);
      }
    }

    dispatch(videosLoad());
    setUploading(false);

    if (uploadedVideoIds.length === 0) {
      setProgressText('');
      const errorMessage = `${t('videoUploadError')}: ${uploadFailures.join('; ')}`;
      setUploadErrorMessage(errorMessage);
      notify(errorMessage, NotificationSeverity.ERROR);
      return;
    }

    await embedVideosInBatch(uploadedVideoIds, videoData.tags, total, uploadFailures);
  };

  // Embed already-uploaded videos through one async batch job and report the
  // outcome. `total` and `priorFailures` let callers fold in earlier failures.
  const embedVideosInBatch = async (
    videoIds: string[],
    tags: string | undefined,
    total: number,
    priorFailures: string[] = [],
  ) => {
    setUploadErrorMessage(null);
    setProcessing(true);
    setProgressText(t('CreatingEmbeddings'));

    let jobStatus: BatchJobStatus;
    try {
      const submit = await submitBatchEmbeddings(videoIds, tags);
      jobStatus = await pollBatchJob(submit.job_id);
    } catch (error: unknown) {
      console.error('Batch embeddings error:', error);
      setProcessing(false);
      setProgressText('');
      dispatch(videosLoad());
      const errorMessage = resolveErrorMessage(error);
      setUploadErrorMessage(errorMessage);
      notify(errorMessage, NotificationSeverity.ERROR);
      return;
    }

    setProcessing(false);
    setProgressText('');
    dispatch(videosLoad());
    dispatch(LoadTags());

    const embedFailed = jobStatus.failed || 0;
    const embedSucceeded = jobStatus.completed || 0;
    const allSucceeded = priorFailures.length === 0 && embedFailed === 0;

    if (allSucceeded) {
      resetForm();
      notify(t('CreatingEmbeddings') + ' ' + t('success'), NotificationSeverity.SUCCESS);
      if (onClose) {
        onClose();
      }
      return;
    }

    const problems: string[] = [...priorFailures];
    jobStatus.items
      .filter((item) => item.status === 'error')
      .forEach((item) => {
        problems.push(`${item.identifier}: ${item.message || t('unknownError')}`);
      });

    const errorMessage = `${embedSucceeded}/${total} ${t('success')}. ${t('videoUploadError')}: ${problems.join('; ')}`;
    setUploadErrorMessage(errorMessage);
    notify(errorMessage, NotificationSeverity.ERROR);
  };

  // Copy every selected recent upload to a new video (isolating per-video copy
  // failures), then embed all the copies through a single async batch job.
  const createEmbeddingsForExistingVideosBatch = async (videos: Video[], videoData: VideoUploadPayload) => {
    const total = videos.length;
    const copyFailures: string[] = [];
    const copiedVideoIds: string[] = [];

    setUploadErrorMessage(null);
    setProcessing(true);

    for (let index = 0; index < total; index += 1) {
      const video = videos[index];
      try {
        setProgressText(`${t('copyingVideo')} (${index + 1}/${total})`);
        copiedVideoIds.push(await copyVideo(video.videoId, videoData.tags));
      } catch (error: unknown) {
        console.error('Video copy error:', error);
        copyFailures.push(`${existingVideoName(video)}: ${resolveErrorMessage(error)}`);
      }
    }

    dispatch(videosLoad());

    if (copiedVideoIds.length === 0) {
      setProcessing(false);
      setProgressText('');
      const errorMessage = `${t('videoUploadError')}: ${copyFailures.join('; ')}`;
      setUploadErrorMessage(errorMessage);
      notify(errorMessage, NotificationSeverity.ERROR);
      return;
    }

    await embedVideosInBatch(copiedVideoIds, videoData.tags, total, copyFailures);
  };

  const triggerCreateEmbedding = async () => {
    const videoData = buildVideoData();

    if (selectedExistingVideos.length === 1) {
      await createEmbeddingForExistingVideo(selectedExistingVideos[0], videoData);
      return;
    }
    if (selectedExistingVideos.length > 1) {
      await createEmbeddingsForExistingVideosBatch(selectedExistingVideos, videoData);
      return;
    }

    await createEmbeddingsForFiles(videoData);
  };

  const reviewNames =
    selectedFiles.length > 0 ? selectedFiles.map((file) => file.name) : selectedExistingVideos.map(existingVideoName);
  const totalFileBytes = selectedFiles.reduce((sum, file) => sum + file.size, 0);
  const tagList = mergeTagInputs(videoTags, selectedTags);

  const streamableHelp = (
    <>
      <div>{t('StreamableHelpText')}</div>
      <code className='vsum-code'>
        ffmpeg -i &lt;input mp4 video&gt; -c copy -map 0 -movflags +faststart &lt;output mp4 video&gt;
      </code>
    </>
  );

  const renderSelectStep = () => (
    <div className='vsum-select'>
      <div
        className={`vsum-drop${dragging ? ' is-dragging' : ''}${selectedFiles.length > 0 ? ' has-file' : ''}`}
        role='button'
        tabIndex={0}
        aria-label={t('indexDropLabel')}
        onClick={() => fileInputRef.current?.click()}
        onKeyDown={(event) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            fileInputRef.current?.click();
          }
        }}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          void handleFileSelect(e.dataTransfer.files);
        }}
      >
        {selectedFiles.length > 0 ? (
          <>
            <b className='vsum-drop__title'>
              {selectedFiles.length === 1 ? selectedFiles[0].name : `${selectedFiles.length} ${t('videosSelected')}`}
            </b>
            <span className='vss-help'>
              {formatBytes(totalFileBytes)} · {t('summaryDropReplace')}
            </span>
            {selectedFiles.length > 1 && (
              <ul className='vidx-files'>
                {selectedFiles.map((file, index) => (
                  <li key={`${file.name}-${index}`} title={file.name}>
                    {file.name}
                  </li>
                ))}
              </ul>
            )}
          </>
        ) : (
          <>
            <b className='vsum-drop__title'>
              {t('indexDropTitle')} <span className='vsum-link'>{t('summaryDropBrowse')}</span>
            </b>
            <span className='vss-help'>{t('indexDropHint')}</span>
          </>
        )}
        <input
          type='file'
          accept='.mp4'
          multiple
          style={{ display: 'none' }}
          ref={fileInputRef}
          onClick={(event) => event.stopPropagation()}
          onChange={(e) => void handleFileSelect(e.target.files)}
        />
      </div>

      {formatError && (
        <div className='vsum-error' role='alert'>
          <strong>{formatError}</strong>
          {formatError === t('OnlyStreamableMp4') && streamableHelp}
        </div>
      )}

      {videos.length > 0 && (
        <section className='vsum-recent' aria-label={t('indexRecentTitle')}>
          <div className='vsum-recent__head'>
            <h4>{selectedFiles.length > 0 ? t('indexRecentInstead') : t('indexRecentTitle')}</h4>
            {videos.length > RECENT_VIDEO_COUNT && (
              <TextInput
                id='indexRecentFilter'
                size='sm'
                labelText={t('summaryRecentFilter')}
                hideLabel
                placeholder={t('summaryRecentFilter')}
                value={recentFilter}
                onChange={(event) => setRecentFilter(event.currentTarget.value)}
              />
            )}
          </div>
          {recentVideos.length === 0 ? (
            <p className='vss-help'>{t('summaryRecentNone')}</p>
          ) : (
            <div className='vsum-recent__grid'>
              {recentVideos.map((video) => {
                const selected = selectedExistingVideos.some((v) => v.videoId === video.videoId);
                return (
                  <button
                    key={video.videoId}
                    type='button'
                    role='checkbox'
                    aria-checked={selected}
                    aria-label={existingVideoName(video)}
                    data-testid={`recent-video-${video.videoId}`}
                    className={`vsum-video${selected ? ' is-on' : ''}`}
                    onClick={() => handleToggleExistingVideo(video)}
                  >
                    <VideoThumb url={buildSafeAssetVideoUrl(video)} active={open} />
                    <span className='vsum-video__name' title={existingVideoName(video)}>
                      {existingVideoName(video)}
                    </span>
                    <span className='vsum-video__date' title={new Date(video.createdAt).toLocaleString()}>
                      {new Date(video.createdAt).toLocaleDateString()}
                    </span>
                    {selected && (
                      <span className='vsum-video__check' aria-hidden='true'>
                        <Checkmark size={14} />
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          )}
        </section>
      )}

      {selectedExistingVideos.length > 0 && (
        <div className='vidx-selection' data-testid='existing-selection' aria-live='polite'>
          <div className='vidx-selection__text'>
            <strong>
              {selectedExistingVideos.length === 1
                ? `${t('selectedVideo')}: ${existingVideoName(selectedExistingVideos[0])}`
                : `${selectedExistingVideos.length} ${t('videosSelected')}`}
            </strong>
            <span className='vss-help' data-testid='existing-copy-hint'>
              {t('existingAddedAsNewCopy')}
            </span>
          </div>
          <button type='button' className='vsum-link' onClick={clearExistingSelection}>
            {t('libClearSelection')}
          </button>
        </div>
      )}
    </div>
  );

  const renderTagsStep = () => (
    <div className='vsum-config'>
      <TextInput
        labelText={t('customVideoTags')}
        helperText={t('videoTagsinfo')}
        onChange={(ev) => setVideoTags(ev.currentTarget.value)}
        id='videoTags'
        placeholder={t('summaryTagsPlaceholder')}
        value={videoTags || ''}
      />
      {suggestedTags && suggestedTags.length > 0 && (
        <MultiSelect
          items={suggestedTags}
          itemToString={(item) => (item ? item : '')}
          selectedItems={selectedTags}
          onChange={(data) => {
            if (data.selectedItems) {
              setSelectedTags(data.selectedItems);
            }
          }}
          id='availabel-tags-selector'
          label={t('availableVideoTags')}
          titleText={t('availableVideoTags')}
          sortItems={() => suggestedTags}
        />
      )}
      <div className='vsum-callout'>
        <Search size={16} aria-hidden='true' />
        <span>{t('indexTagsCallout')}</span>
      </div>
    </div>
  );

  const renderReviewStep = () => (
    <div className='vsum-review'>
      <div className='vsum-review__video'>
        <VideoThumb url={safeVideoPreviewUrl} large active={open} />
        <div className='vsum-review__meta'>
          {reviewNames.length <= 1 && <span className='vss-help'>{t('videoNameLabel')}</span>}
          <h4>{reviewNames.length > 1 ? `${reviewNames.length} ${t('videosSelected')}` : displayFileName || '-'}</h4>
          <span className='vss-help'>
            {selectedFiles.length > 0
              ? `${t('indexSourceUpload')} · ${formatBytes(totalFileBytes)}`
              : t('indexSourceExisting', { count: reviewNames.length })}
          </span>
          {tagList.length > 0 && (
            <div className='vsum-tags'>
              {tagList.map((tag) => (
                <span key={tag} className='vlib-count'>
                  {tag}
                </span>
              ))}
            </div>
          )}
        </div>
      </div>

      <dl className='vsum-table'>
        {reviewNames.length > 1 && (
          <div>
            <dt>{t('libTitle')}</dt>
            <dd>
              {reviewNames.map((name, index) => (
                <span key={`${name}-${index}`} className='vsum-table__line' title={name}>
                  {name}
                </span>
              ))}
            </dd>
          </div>
        )}
        {selectedExistingVideos.length === 1 && (
          <div>
            <dt>{t('uploadedOn')}</dt>
            <dd>{new Date(selectedExistingVideos[0].createdAt).toLocaleString()}</dd>
          </div>
        )}
        <div>
          <dt>{t('libColTags')}</dt>
          <dd>{tagList.length > 0 ? tagList.join(', ') : t('timeFilterNone')}</dd>
        </div>
      </dl>

      <div className='vsum-callout'>
        <Time size={16} aria-hidden='true' />
        <span>{t('indexReviewCallout')}</span>
      </div>

      {uploadErrorMessage && (
        <div className='vsum-error' role='alert'>
          <strong>{uploadErrorMessage}</strong>
          {uploadErrorMessage === t('OnlyStreamableMp4') && streamableHelp}
        </div>
      )}
      {uploading && (
        <ProgressBar value={uploadProgress} helperText={uploadProgress.toFixed(2) + '%'} label={progressText} />
      )}
      {processing && <ProgressBar label={progressText} />}
    </div>
  );

  return (
    <>
      <ModalBody className='vsum-body'>
        <p className='vsum-subtitle'>{t('indexDialogSubtitle')}</p>
        <ol className='vsum-steps' aria-label={t('summaryStepsLabel')}>
          {timelineSteps.map((label, idx) => {
            const state = step === idx ? 'is-active' : step > idx ? 'is-done' : '';
            return (
              <Fragment key={label}>
                <li className={`vsum-steps__item ${state}`} aria-current={step === idx ? 'step' : undefined}>
                  <span className='vsum-steps__dot'>{step > idx ? <Checkmark size={14} /> : idx + 1}</span>
                  <span>{label}</span>
                </li>
                {idx < timelineSteps.length - 1 && <li className='vsum-steps__bar' aria-hidden='true' />}
              </Fragment>
            );
          })}
        </ol>
        {step === 0 && renderSelectStep()}
        {step === 1 && renderTagsStep()}
        {step === 2 && renderReviewStep()}
      </ModalBody>
      <ModalFooter className='vsum-footer'>
        {step === 0 ? (
          <>
            <Button
              kind='secondary'
              onClick={() => {
                resetForm();
                if (onClose) {
                  onClose();
                }
              }}
            >
              {t('cancel')}
            </Button>
            <Button kind='primary' renderIcon={ArrowRight} disabled={!hasSelection} onClick={() => setStep(1)}>
              {t('Next', 'Next')}
            </Button>
          </>
        ) : step === 1 ? (
          <>
            <Button
              kind='secondary'
              disabled={uploading || processing}
              onClick={() => {
                clearErrorState();
                setStep(0);
              }}
            >
              {t('Back', 'Back')}
            </Button>
            <Button
              kind='primary'
              renderIcon={ArrowRight}
              disabled={uploading || !hasSelection}
              onClick={() => {
                clearErrorState();
                setStep(2);
              }}
            >
              {t('Next', 'Next')}
            </Button>
          </>
        ) : (
          <>
            <Button
              kind='secondary'
              disabled={uploading || processing}
              onClick={() => {
                clearErrorState();
                setStep(1);
              }}
            >
              {t('Back', 'Back')}
            </Button>
            <Button
              kind='primary'
              renderIcon={Search}
              disabled={uploading || processing || !hasSelection}
              onClick={triggerCreateEmbedding}
            >
              {uploading ? t('uploadingVideoState') : t('CreateVideoEmbedding')}
            </Button>
          </>
        )}
      </ModalFooter>
    </>
  );
}
