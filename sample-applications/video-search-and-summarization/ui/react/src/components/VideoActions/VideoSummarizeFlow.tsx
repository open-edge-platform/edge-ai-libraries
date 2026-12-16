// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { ArrowRight, Checkmark, Information, MagicWand, Time } from '@carbon/icons-react';
import { useTranslation } from 'react-i18next';
import { useState, useRef, useEffect, Fragment, useCallback, useMemo } from 'react';
import type { MouseEvent } from 'react';
import {
  Accordion,
  AccordionItem,
  Button,
  ModalBody,
  ModalFooter,
  MultiSelect,
  ProgressBar,
  Select,
  SelectItem,
  TextInput,
  Toggletip,
  ToggletipButton,
  ToggletipContent,
} from '@carbon/react';

import { useAppSelector, useAppDispatch } from '../../redux/store';
import { SearchSelector } from '../../redux/search/searchSlice';
import { SummaryActions } from '../../redux/summary/summarySlice';
import { VideoChunkActions } from '../../redux/summary/videoChunkSlice';
import { VideoFramesAction } from '../../redux/summary/videoFrameSlice';
import { UIActions } from '../../redux/ui/ui.slice';
import { MuxFeatures } from '../../redux/ui/ui.model';
import { videosLoad, videosSelector } from '../../redux/video/videoSlice';
import { Video } from '../../redux/video/video';
import { EVAMPipelines, SystemConfigWithMeta } from '../../redux/summary/summary';
import { SummaryPipelineDTO } from '../../redux/summary/summaryPipeline';
import {
  DeploymentModel,
  matchPreset,
  SettingsLimits,
  SummaryPreset,
  SummaryPresetValues,
} from '../../redux/settings/settings';
import { settingsApi } from '../../redux/settings/settingsApi';
import { APP_URL, ASSETS_ENDPOINT } from '../../config';
import { PromptInput } from '../Prompts/PromptInput';
import { NotificationSeverity, notify } from '../Notification/notify';
import { getSafePreviewVideoUrl } from '../../utils/util';
import axios from 'axios';
import { videoDisplayName } from '../Videos/videoLibrary';
import VideoThumb from '../Videos/VideoThumb';
import { IntField, PipelineChoice, pipelineOptions, SwitchField } from '../Settings/SettingsControls';
import { estimateChunks, validateSampling } from '../Settings/settingsForm';
import { mergeTagInputs } from '../../utils/tags';
import { searchIndexKind } from '../../utils/featureFlags';
import '../Videos/Videos.scss';
import '../Settings/Settings.scss';
import './SummarizeFlow.scss';

const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null;

const toIdString = (value: unknown): string | undefined => {
  if (typeof value === 'string' && value.trim().length > 0) {
    return value;
  }
  if (typeof value === 'number') {
    return value.toString();
  }
  return undefined;
};

const walkPath = (source: unknown, path: string[]): unknown => {
  let current: unknown = source;
  for (const segment of path) {
    if (!isRecord(current)) {
      return undefined;
    }
    current = current[segment];
  }
  return current;
};

const gatherCandidates = (input: unknown): unknown[] => {
  const candidates: unknown[] = [];
  let current: unknown = input;
  let depth = 0;
  while (current !== undefined && depth < 4) {
    candidates.push(current);
    if (!isRecord(current) || !('data' in current)) {
      break;
    }
    current = (current as Record<string, unknown>).data;
    depth += 1;
  }
  return candidates;
};

const pickFirstId = (value: unknown, paths: string[][]): string | undefined => {
  for (const candidate of gatherCandidates(value)) {
    for (const path of paths) {
      const potential = toIdString(walkPath(candidate, path));
      if (potential) {
        return potential;
      }
    }
  }
  return undefined;
};

/** Used when `/app/settings` is unavailable; the server still validates the run. */
const fallbackLimits = (multiFrame: number | undefined): SettingsLimits => ({
  multiFrame: multiFrame ?? 12,
  chunkDurationMin: 2,
  chunkDurationMax: Number.MAX_SAFE_INTEGER,
  samplingFrameMin: 2,
  searchMaxResultsMax: 20,
  promptMaxLength: 20000,
});

const RECENT_VIDEO_COUNT = 6;

const formatBytes = (bytes: number) =>
  bytes >= 1024 * 1024 * 1024
    ? `${(bytes / 1024 / 1024 / 1024).toFixed(1)} GB`
    : bytes >= 1024 * 1024
      ? `${(bytes / 1024 / 1024).toFixed(1)} MB`
      : `${Math.max(1, Math.round(bytes / 1024))} KB`;

const formatDuration = (seconds: number) => {
  const total = Math.round(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = String(total % 60).padStart(2, '0');
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${s}` : `${m}:${s}`;
};

interface PresetOption {
  id: string;
  name: string;
  values: SummaryPresetValues;
}

export interface VideoSummarizeFlowProps {
  onClose?: () => void;
  /** Already-uploaded video to preselect, e.g. when opened from the Videos page. */
  initialVideo?: Video | null;
  /** Whether the hosting dialog is visible; saved settings and presets are refreshed when it opens. */
  open?: boolean;
}

export default function VideoSummarizeFlow({ onClose, initialVideo, open = true }: VideoSummarizeFlowProps) {
  // API endpoints
  const summaryApi = `${APP_URL}/summary`;
  const videoUploadAPi = `${APP_URL}/videos`;
  const stateApi = `${APP_URL}/states`;

  const { t } = useTranslation();
  const dispatch = useAppDispatch();
  const { suggestedTags } = useAppSelector(SearchSelector);
  const { videos } = useAppSelector(videosSelector);

  // UI State
  const [step, setStep] = useState(0);
  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [processing, setProcessing] = useState(false);
  const [progressText, setProgressText] = useState('');
  const [uploadError, setUploadError] = useState(false);
  const [formatError, setFormatError] = useState<string | null>(null);
  const [uploadErrorMessage, setUploadErrorMessage] = useState<string | null>(null);
  const [recentFilter, setRecentFilter] = useState('');

  // Video & Summary State
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [selectedExistingVideo, setSelectedExistingVideo] = useState<Video | null>(null);
  const [summaryName, setSummaryName] = useState('');
  const [videoTags, SetVideoTags] = useState<string | null>('');
  const [selectedTags, setSelectedTags] = useState<string[]>([]);
  const [tagsMenuOpen, setTagsMenuOpen] = useState(false);
  const [videoPreviewUrl, setVideoPreviewUrl] = useState<string | null>(null);
  const [probedDuration, setProbedDuration] = useState<{ url: string; seconds: number } | null>(null);

  // Configuration State
  // Until saved settings load, start from the server's defaults (the Balanced preset).
  const [chunkDuration, setChunkDuration] = useState(18);
  const [sampleFrame, setSampleFrame] = useState(6);
  const [frameOverlap, setFrameOverlap] = useState(0);
  const [audio, setAudio] = useState(true);
  const [selectedAudioModel, setSelectedAudioModel] = useState<string>('');
  const [useAudioSummary, setUseAudioSummary] = useState(false);
  const [produceFinalSummary, setProduceFinalSummary] = useState(true);
  const [systemConfig, setSystemConfig] = useState<SystemConfigWithMeta>();
  const [selectedEvamPipeline, setSelectedEvamPipeline] = useState<EVAMPipelines | undefined>();

  // Saved defaults and presets (Settings page); absent when the server has none.
  const [savedDefaults, setSavedDefaults] = useState<SummaryPresetValues | null>(null);
  const [limits, setLimits] = useState<SettingsLimits | null>(null);
  const [presets, setPresets] = useState<SummaryPreset[]>([]);
  const [models, setModels] = useState<DeploymentModel[]>([]);
  const [saveAsOpen, setSaveAsOpen] = useState(false);
  const [presetName, setPresetName] = useState('');
  const [savingPreset, setSavingPreset] = useState(false);

  // Prompt State
  const [framePrompt, setFramePrompt] = useState('');
  const [mapPrompt, setMapPrompt] = useState('');
  const [reducePrompt, setReducePrompt] = useState('');
  const [singleReducePrompt, setSingleReducePrompt] = useState('');

  // Accordion State - track which items are open
  const [accordionOpen, setAccordionOpen] = useState({
    ingestion: true,
    audio: false,
    prompts: false,
  });

  // Refs
  const fileInputRef = useRef<HTMLInputElement>(null);
  const videoLabelRef = useRef<HTMLInputElement>(null);
  const videoPreviewUrlRef = useRef<string | null>(null);
  const safeVideoPreviewUrl = useMemo(
    () => getSafePreviewVideoUrl(videoPreviewUrl, ASSETS_ENDPOINT),
    [videoPreviewUrl],
  );
  const shouldKeepTagsMenuOpenRef = useRef(false);
  const videoDuration = probedDuration && probedDuration.url === safeVideoPreviewUrl ? probedDuration.seconds : null;

  const calculatedMultiFrame = useMemo(() => sampleFrame + frameOverlap, [sampleFrame, frameOverlap]);

  const recentVideos = useMemo(() => {
    const needle = recentFilter.trim().toLowerCase();
    return [...videos]
      .sort((a, b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime())
      .filter((video) => !needle || videoDisplayName(video).toLowerCase().includes(needle))
      .slice(0, RECENT_VIDEO_COUNT);
  }, [videos, recentFilter]);

  const sampling: SummaryPresetValues = {
    chunkDuration,
    samplingFrame: sampleFrame,
    frameOverlap,
    evamPipeline:
      selectedEvamPipeline ??
      (systemConfig?.evamPipeline as EVAMPipelines | undefined) ??
      EVAMPipelines.OBJECT_DETECTION,
  };
  const effectiveLimits = limits ?? fallbackLimits(systemConfig?.multiFrame);
  const samplingErrors = validateSampling(sampling, effectiveLimits);
  const samplingInvalid = Object.keys(samplingErrors).length > 0;
  const samplingError = (key: keyof SummaryPresetValues) =>
    samplingErrors[key] ? t(samplingErrors[key]!, { ...effectiveLimits }) : undefined;

  // A separate "Defaults" chip only appears when the saved defaults match no preset (e.g. Balanced).
  const presetOptions: PresetOption[] = useMemo(
    () => [
      ...(savedDefaults && !matchPreset(presets, savedDefaults)
        ? [{ id: 'defaults', name: t('summaryPresetDefaults'), values: savedDefaults }]
        : []),
      ...presets.map((preset) => ({ id: preset.id, name: preset.name, values: preset })),
    ],
    [savedDefaults, presets, t],
  );
  const activePreset = presetOptions.find((option) => matchPreset([option.values as SummaryPreset], sampling));

  const pipelines = pipelineOptions(systemConfig?.meta?.evamPipelines);
  const pipelineName = (value: string) => pipelines.find((option) => option.value === value)?.name ?? value;
  const chunkEstimate = estimateChunks(videoDuration, chunkDuration);

  const editedPrompts = systemConfig
    ? [
        framePrompt !== systemConfig.framePrompt && t('FramePrompt'),
        mapPrompt !== systemConfig.summaryMapPrompt && t('SummaryPrompt'),
        reducePrompt !== systemConfig.summaryReducePrompt && t('SummaryReducePrompt'),
        singleReducePrompt !== systemConfig.summarySinglePrompt && t('SummarySinglePrompt'),
      ].filter((label): label is string => Boolean(label))
    : [];

  useEffect(() => {
    if (systemConfig) {
      setFramePrompt(systemConfig.framePrompt);
      setMapPrompt(systemConfig.summaryMapPrompt);
      setReducePrompt(systemConfig.summaryReducePrompt);
      setSingleReducePrompt(systemConfig.summarySinglePrompt);
    }
  }, [systemConfig]);

  useEffect(() => {
    if (step !== 1) {
      setTagsMenuOpen(false);
      shouldKeepTagsMenuOpenRef.current = false;
    }
  }, [step]);

  // Read the video length (for the chunk estimate) without rendering a player.
  useEffect(() => {
    if (!safeVideoPreviewUrl) return;
    const probe = document.createElement('video');
    const onMeta = () => {
      if (Number.isFinite(probe.duration) && probe.duration > 0) {
        setProbedDuration({ url: safeVideoPreviewUrl, seconds: probe.duration });
      }
    };
    probe.preload = 'metadata';
    probe.muted = true;
    probe.addEventListener('loadedmetadata', onMeta);
    probe.src = safeVideoPreviewUrl;
    return () => {
      probe.removeEventListener('loadedmetadata', onMeta);
      probe.removeAttribute('src');
    };
  }, [safeVideoPreviewUrl]);

  const applySampling = (values: SummaryPresetValues) => {
    setChunkDuration(values.chunkDuration);
    setSampleFrame(values.samplingFrame);
    setFrameOverlap(values.frameOverlap);
    setSelectedEvamPipeline(values.evamPipeline);
  };

  // Settings and presets can change while the dialog is closed, so they are re-read on every open.
  const loadSettings = useCallback(async (seed: boolean, config?: SystemConfigWithMeta) => {
    const [saved, savedPresets, deployedModels] = await Promise.allSettled([
      settingsApi.get(),
      settingsApi.presets(),
      settingsApi.models(),
    ]);
    const values = saved.status === 'fulfilled' ? saved.value?.values : undefined;
    if (values) {
      const defaults: SummaryPresetValues = {
        chunkDuration: values.chunkDuration,
        samplingFrame: values.samplingFrame,
        frameOverlap: values.frameOverlap,
        evamPipeline: values.evamPipeline,
      };
      setSavedDefaults(defaults);
      setLimits(saved.status === 'fulfilled' ? (saved.value.limits ?? null) : null);
      if (seed) {
        setChunkDuration(defaults.chunkDuration);
        setSampleFrame(defaults.samplingFrame);
        setFrameOverlap(defaults.frameOverlap);
        setSelectedEvamPipeline(defaults.evamPipeline);
        setAudio(values.audioEnabled);
        setProduceFinalSummary(values.produceFinalSummary);
        setUseAudioSummary(values.audioUseFullTranscriptSummary);
      }
    } else if (seed) {
      setSavedDefaults(
        config
          ? {
              chunkDuration: 18,
              samplingFrame: 6,
              frameOverlap: Number(config.frameOverlap) || 0,
              evamPipeline: (config.evamPipeline ?? EVAMPipelines.OBJECT_DETECTION) as EVAMPipelines,
            }
          : null,
      );
      setLimits(null);
    }
    setPresets(savedPresets.status === 'fulfilled' && Array.isArray(savedPresets.value) ? savedPresets.value : []);
    setModels(deployedModels.status === 'fulfilled' && Array.isArray(deployedModels.value) ? deployedModels.value : []);
  }, []);

  const resetForm = useCallback(async () => {
    // Clean up video preview URL first
    if (videoPreviewUrlRef.current) {
      URL.revokeObjectURL(videoPreviewUrlRef.current);
      videoPreviewUrlRef.current = null;
    }
    setVideoPreviewUrl(null);
    setSelectedFile(null);
    setSelectedExistingVideo(null);
    setSummaryName('');
    setSampleFrame(8);
    setChunkDuration(8);
    setFrameOverlap(0);
    setProgressText('');
    setUploadProgress(0);
    setUploading(false);
    setProcessing(false);
    setFormatError(null);
    setUploadErrorMessage(null);
    setStep(0);
    SetVideoTags('');
    setSelectedTags([]);
    setTagsMenuOpen(false);
    setRecentFilter('');
    setSaveAsOpen(false);
    setPresetName('');
    shouldKeepTagsMenuOpenRef.current = false;
    if (fileInputRef.current) fileInputRef.current.value = '';
    if (videoLabelRef.current) videoLabelRef.current.value = '';

    // Load videos list for the selector
    dispatch(videosLoad());

    let config: SystemConfigWithMeta | undefined;
    try {
      const res = await axios.get<SystemConfigWithMeta>(`${APP_URL}/app/config`);
      if (res.data) {
        config = res.data;
        setSystemConfig(res.data);
        setSelectedAudioModel(res.data.meta?.defaultAudioModel ?? '');
        setUseAudioSummary(res.data.audioUseFullTranscriptSummary ?? false);
        setProduceFinalSummary(res.data.produceFinalSummary ?? true);
        setFrameOverlap(Number(res.data.frameOverlap) || 0);
        setSelectedEvamPipeline(
          (res.data.evamPipeline ??
            res.data.meta?.evamPipelines?.[0]?.value ??
            EVAMPipelines.OBJECT_DETECTION) as EVAMPipelines,
        );
      }
    } catch (error) {
      console.error('Failed to load system config:', error);
    }

    // Saved defaults from the Settings page seed the form; the presets add one-click alternatives.
    await loadSettings(true, config);
  }, [dispatch, loadSettings]);

  const clearErrorState = useCallback(() => {
    setUploadErrorMessage(null);
    setUploadProgress(0);
    setProgressText('');
    setUploadError(false);
  }, []);

  useEffect(() => {
    void resetForm();
    dispatch(UIActions.closePrompt());
  }, [resetForm, dispatch]);

  // Re-seed the sampling values only while nothing has been configured yet.
  const wasOpenRef = useRef(open);
  useEffect(() => {
    if (open && !wasOpenRef.current) void loadSettings(step === 0);
    wasOpenRef.current = open;
  }, [open, step, loadSettings]);

  // Must run after the reset above, which clears any selection.
  useEffect(() => {
    if (initialVideo) {
      handleSelectExistingVideo(initialVideo);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialVideo]);

  // Initialize selected audio model from system config
  useEffect(() => {
    if (systemConfig?.meta?.defaultAudioModel && !selectedAudioModel) {
      setSelectedAudioModel(systemConfig.meta.defaultAudioModel);
    }
  }, [systemConfig, selectedAudioModel]);

  useEffect(() => {
    if (step !== 2) {
      clearErrorState();
    }
  }, [step, clearErrorState]);

  // Cleanup video preview URL on unmount
  useEffect(() => {
    return () => {
      if (videoPreviewUrlRef.current) {
        URL.revokeObjectURL(videoPreviewUrlRef.current);
      }
    };
  }, []);

  useEffect(() => {
    if (selectedFile) {
      const fileName = selectedFile.name.replace(/\.mp4$/i, '');
      setSummaryName(fileName);
      if (videoLabelRef.current) {
        videoLabelRef.current.value = fileName;
      }
      // Clear existing video selection when a new file is selected
      setSelectedExistingVideo(null);
    }
  }, [selectedFile]);

  // Handle existing video selection
  useEffect(() => {
    if (selectedExistingVideo) {
      const videoName = videoDisplayName(selectedExistingVideo);
      setSummaryName(videoName);
      if (videoLabelRef.current) {
        videoLabelRef.current.value = videoName;
      }
      if (selectedExistingVideo.tags && selectedExistingVideo.tags.length > 0) {
        setSelectedTags(selectedExistingVideo.tags);
      }
    }
  }, [selectedExistingVideo]);

  // Helper to build summary pipeline DTO
  const getSummaryPipelineDTO = (videoId: string): SummaryPipelineDTO => {
    const title = summaryName || (selectedFile ? selectedFile.name.replace(/\.mp4$/i, '') : '');

    const fallbackEvamPipeline =
      (selectedEvamPipeline as EVAMPipelines | undefined) ??
      systemConfig?.evamPipeline ??
      systemConfig?.meta?.evamPipelines?.[0]?.value ??
      EVAMPipelines.OBJECT_DETECTION;

    const pipelineData: SummaryPipelineDTO = {
      evam: { evamPipeline: fallbackEvamPipeline },
      sampling: {
        chunkDuration,
        samplingFrame: sampleFrame,
        frameOverlap,
        multiFrame: calculatedMultiFrame,
      },
      prompts: {
        framePrompt,
        summaryMapPrompt: mapPrompt,
        summaryReducePrompt: reducePrompt,
        summarySinglePrompt: singleReducePrompt,
      },
      videoId,
      title,
      produceFinalSummary,
    };

    if (audio && systemConfig?.meta.defaultAudioModel) {
      pipelineData.audio = {
        audioModel: selectedAudioModel || systemConfig.meta.defaultAudioModel,
        useFullTranscriptSummary: produceFinalSummary && useAudioSummary,
      };
    }

    return pipelineData;
  };

  const triggerSummaryPipeline = async (videoId: string): Promise<unknown> => {
    const pipelineData = getSummaryPipelineDTO(videoId);
    try {
      const response = await axios.post(summaryApi, pipelineData, {
        headers: { 'Content-Type': 'application/json' },
      });
      return response.data;
    } catch (error) {
      console.error('Failed to trigger summary pipeline:', error);
      setProgressText(t('errorTriggeringPipeline', 'Unable to trigger summary pipeline.'));
      throw error;
    }
  };

  const fetchUIState = async (stateId: string) => {
    return axios.get(`${stateApi}/${stateId}`);
  };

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

  const validateAndPrepareSummaryName = () => {
    let effectiveSummaryName = summaryName;
    if ((!effectiveSummaryName || effectiveSummaryName.trim() === '') && selectedFile) {
      effectiveSummaryName = selectedFile.name.replace(/\.mp4$/i, '');
      setSummaryName(effectiveSummaryName);
    }
    return effectiveSummaryName;
  };

  const prepareVideoUploadData = (effectiveSummaryName: string) => {
    const videoData: { tags?: string; name?: string } = {};
    const tags = mergeTagInputs(videoTags, selectedTags);
    if (tags.length > 0) videoData.tags = tags.join(',');
    videoData.name = effectiveSummaryName;
    return videoData;
  };

  const uploadVideo = async (videoData: { tags?: string; name?: string }) => {
    if (!selectedFile) {
      throw new Error('No video file selected.');
    }

    const formData = new FormData();
    formData.append('video', selectedFile);
    if (videoData.tags) formData.append('tags', videoData.tags);
    if (videoData.name) formData.append('name', videoData.name);

    return axios.post(videoUploadAPi, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      onUploadProgress: (ev) => setUploadProgress((ev.progress ?? 0) * 100),
    });
  };

  const extractVideoId = (uploadResponse: unknown) =>
    pickFirstId(uploadResponse, [
      ['videoId'],
      ['video_id'],
      ['id'],
      ['video', 'videoId'],
      ['video', 'video_id'],
      ['video', 'id'],
      ['payload', 'videoId'],
      ['payload', 'video_id'],
      ['payload', 'id'],
      ['data', 'videoId'],
      ['data', 'video_id'],
      ['data', 'id'],
    ]);

  const resolveSummaryPipelineId = (pipelineRes: unknown) =>
    pickFirstId(pipelineRes, [
      ['summaryPipelineId'],
      ['summary_pipeline_id'],
      ['stateId'],
      ['state_id'],
      ['pipelineId'],
      ['pipeline_id'],
      ['id'],
      ['payload', 'summaryPipelineId'],
      ['payload', 'summary_pipeline_id'],
      ['payload', 'stateId'],
      ['payload', 'state_id'],
      ['payload', 'id'],
      ['data', 'summaryPipelineId'],
      ['data', 'summary_pipeline_id'],
      ['data', 'stateId'],
      ['data', 'state_id'],
      ['data', 'pipelineId'],
      ['data', 'pipeline_id'],
      ['data', 'id'],
    ]);

  const handleSummaryPipelineResult = async (pipelineRes: unknown) => {
    const summaryPipelineId = resolveSummaryPipelineId(pipelineRes);
    if (!summaryPipelineId) {
      setProgressText(t('errorFetchingSummary', 'Unable to start summary - missing pipeline identifier.'));
      console.error('Missing summary pipeline identifier in response:', pipelineRes);
      return;
    }

    setProgressText(t('Fetching summary state...'));
    const uiState = await fetchUIState(summaryPipelineId);

    if (uiState) {
      dispatch(SummaryActions.addSummary(uiState.data));
      dispatch(SummaryActions.selectSummary(summaryPipelineId));
      dispatch(VideoChunkActions.setSelectedSummary(summaryPipelineId));
      dispatch(VideoFramesAction.selectSummary(summaryPipelineId));
      dispatch(UIActions.setMux(MuxFeatures.SUMMARY));
      setProgressText(t('allDone'));
      void resetForm();
      if (onClose) onClose();
    }
  };

  const triggerSummary = async () => {
    try {
      const effectiveSummaryName = validateAndPrepareSummaryName();
      if (!effectiveSummaryName || effectiveSummaryName.trim() === '') {
        setProgressText('Summary name (title) is required.');
        return;
      }

      setUploadError(false);

      let videoIdToUse: string | undefined;

      if (selectedExistingVideo) {
        // Use existing video - skip upload
        setProcessing(true);
        setProgressText(t('TriggeringPipeline'));
        videoIdToUse = selectedExistingVideo.videoId;
      } else {
        setUploading(true);
        setProgressText(t('uploadingVideo'));

        const videoData = prepareVideoUploadData(effectiveSummaryName);
        const videoRes = await uploadVideo(videoData);

        dispatch(videosLoad());
        setUploading(false);
        setProcessing(true);

        videoIdToUse = extractVideoId(videoRes);

        if (!videoIdToUse) {
          setProgressText(t('errorMissingVideoId', 'Upload succeeded but no video identifier was returned.'));
          console.error('Unable to resolve video identifier from upload response:', videoRes?.data ?? videoRes);
          return;
        }
      }

      setProgressText(t('TriggeringPipeline'));
      const pipelineRes = await triggerSummaryPipeline(videoIdToUse);
      await handleSummaryPipelineResult(pipelineRes);
    } catch (error: unknown) {
      console.error('Video upload/processing error:', error);
      setUploading(false);
      setProcessing(false);

      let errorMessage = t('videoUploadError');

      if (axios.isAxiosError(error)) {
        const responseMessage = error.response?.data?.message;
        const status = error.response?.status;
        const timeoutHit =
          error.code === 'ECONNABORTED' || status === 504 || /timeout/i.test(responseMessage || error.message || '');

        if (timeoutHit) {
          errorMessage = t('timeoutError');
        } else if (responseMessage) {
          errorMessage = responseMessage;
        } else if (error.message) {
          errorMessage = error.message;
        }
      } else if (error instanceof Error) {
        errorMessage = error.message;
      }

      setUploadErrorMessage(errorMessage);
      notify(errorMessage, NotificationSeverity.ERROR);
      setProgressText('');
      setUploadError(true);
    }
  };

  // Handler for selecting an existing video
  const handleSelectExistingVideo = (video: Video) => {
    if (videoPreviewUrlRef.current) {
      URL.revokeObjectURL(videoPreviewUrlRef.current);
      videoPreviewUrlRef.current = null;
    }
    setSelectedFile(null);
    if (fileInputRef.current) {
      fileInputRef.current.value = '';
    }
    setFormatError(null);
    setSelectedExistingVideo(video);
    setVideoPreviewUrl(buildSafeAssetVideoUrl(video));
  };

  const clearSelection = () => {
    if (videoPreviewUrlRef.current) {
      URL.revokeObjectURL(videoPreviewUrlRef.current);
      videoPreviewUrlRef.current = null;
    }
    setVideoPreviewUrl(null);
    setSelectedFile(null);
    setSelectedExistingVideo(null);
    setSummaryName('');
    setSelectedTags([]);
    if (fileInputRef.current) fileInputRef.current.value = '';
  };

  const onRecentVideoClick = (event: MouseEvent<HTMLButtonElement>) => {
    const video = videos.find((item) => item.videoId === event.currentTarget.dataset.videoId);
    if (!video) return;
    if (selectedExistingVideo?.videoId === video.videoId) clearSelection();
    else handleSelectExistingVideo(video);
  };

  const handleFileSelect = async (files: FileList | null) => {
    if (files && files.length > 0) {
      const file = files[0];

      const fileName = file.name.toLowerCase();
      const fileType = file.type;

      if (!fileName.endsWith('.mp4') && fileType !== 'video/mp4') {
        setFormatError(t('invalidVideoFormat'));
        setSelectedFile(null);
        setVideoPreviewUrl(null);
        if (fileInputRef.current) {
          fileInputRef.current.value = '';
        }
        return;
      }

      try {
        const streamable = await isStreamable(file);
        if (!streamable) {
          setFormatError(t('OnlyStreamableMp4'));
          setSelectedFile(null);
          setVideoPreviewUrl(null);
          if (fileInputRef.current) {
            fileInputRef.current.value = '';
          }
          return;
        }
      } catch (error) {
        console.error('Error checking streamability:', error);
      }

      setFormatError(null);
      setUploadError(false);
      setProgressText('');

      if (videoPreviewUrlRef.current) {
        URL.revokeObjectURL(videoPreviewUrlRef.current);
      }

      setSelectedFile(file);
      const previewUrl = URL.createObjectURL(file);
      videoPreviewUrlRef.current = previewUrl;
      setVideoPreviewUrl(previewUrl);
    }
  };

  const infoToggletip = (tooltipContent: string) => (
    <Toggletip autoAlign>
      <ToggletipButton label={t('info')}>
        <Information />
      </ToggletipButton>
      <ToggletipContent>{tooltipContent}</ToggletipContent>
    </Toggletip>
  );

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

      if (moovIndex === -1 || mdatIndex === -1) return false;

      return moovIndex < mdatIndex;
    } catch (error) {
      console.error('Error checking streamability:', error);
      return false;
    }
  };

  const savePreset = async () => {
    const name = presetName.trim();
    if (!name || samplingInvalid) return;
    if (presets.some((preset) => preset.name.toLowerCase() === name.toLowerCase())) {
      notify(t('settingsPresetNameTaken'), NotificationSeverity.ERROR);
      return;
    }
    setSavingPreset(true);
    try {
      const created = await settingsApi.createPreset({ ...sampling, name });
      setPresets((current) => [...current, created]);
      setSaveAsOpen(false);
      setPresetName('');
      notify(t('settingsPresetSaved', { name }), NotificationSeverity.SUCCESS);
    } catch (error) {
      const message = axios.isAxiosError(error) ? error.response?.data?.message : undefined;
      notify(
        Array.isArray(message) ? message.join('; ') : (message ?? t('settingsSaveFailed')),
        NotificationSeverity.ERROR,
        8000,
      );
    } finally {
      setSavingPreset(false);
    }
  };

  const timelineSteps = useMemo(() => [t('summaryStepSelect'), t('summaryStepConfigure'), t('ReviewAndCreate')], [t]);

  const selectedName = selectedFile
    ? selectedFile.name
    : selectedExistingVideo
      ? videoDisplayName(selectedExistingVideo)
      : null;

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
        className={`vsum-drop${dragging ? ' is-dragging' : ''}${selectedFile ? ' has-file' : ''}`}
        role='button'
        tabIndex={0}
        aria-label={t('summaryDropLabel')}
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
        {selectedFile ? (
          <>
            <b className='vsum-drop__title'>{selectedFile.name}</b>
            <span className='vss-help'>
              {formatBytes(selectedFile.size)}
              {videoDuration ? ` · ${formatDuration(videoDuration)}` : ''} · {t('summaryDropReplace')}
            </span>
          </>
        ) : (
          <>
            <b className='vsum-drop__title'>
              {t('summaryDropTitle')} <span className='vsum-link'>{t('summaryDropBrowse')}</span>
            </b>
            <span className='vss-help'>{t('summaryDropHint')}</span>
          </>
        )}
        <input
          type='file'
          accept='.mp4'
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
        <section className='vsum-recent' aria-label={t('summaryRecentTitle')}>
          <div className='vsum-recent__head'>
            <h4>{selectedFile ? t('summaryRecentInstead') : t('summaryRecentTitle')}</h4>
            {videos.length > RECENT_VIDEO_COUNT && (
              <TextInput
                id='recentVideoFilter'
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
                const selected = selectedExistingVideo?.videoId === video.videoId;
                return (
                  <button
                    key={video.videoId}
                    type='button'
                    className={`vsum-video${selected ? ' is-on' : ''}`}
                    aria-pressed={selected}
                    data-video-id={video.videoId}
                    onClick={onRecentVideoClick}
                  >
                    <VideoThumb url={buildSafeAssetVideoUrl(video)} active={open} />
                    <span className='vsum-video__name' title={videoDisplayName(video)}>
                      {videoDisplayName(video)}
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
    </div>
  );

  const renderPresetCallout = () => (
    <div className='vsum-preset' data-testid='summary-preset'>
      <MagicWand size={20} aria-hidden='true' className='vsum-preset__icon' />
      <div className='vsum-preset__body'>
        <p>
          <b>
            {t('summaryPresetLabel')}: {activePreset ? activePreset.name : t('summaryPresetCustom')}
          </b>
          <span className='vss-help'>
            {' '}
            —{' '}
            {t('summaryPresetDescribe', {
              chunk: chunkDuration,
              frames: sampleFrame,
              overlap: frameOverlap,
              pipeline: pipelineName(sampling.evamPipeline),
            })}
          </span>
        </p>
        <div className='vsum-chips' role='group' aria-label={t('settingsTab_presets')}>
          {presetOptions.map((option) => (
            <button
              key={option.id}
              type='button'
              className='vsum-chip'
              aria-pressed={activePreset?.id === option.id}
              onClick={() => applySampling(option.values)}
            >
              {option.name}
            </button>
          ))}
          {!activePreset && (
            <span className='vsum-chip is-static' aria-current='true'>
              {t('summaryPresetCustom')}
            </span>
          )}
          {!activePreset && !saveAsOpen && (
            <button type='button' className='vsum-link' onClick={() => setSaveAsOpen(true)}>
              {t('summaryPresetSaveAs')}
            </button>
          )}
        </div>
        {saveAsOpen && !activePreset && (
          <form
            className='vsum-saveas'
            onSubmit={(event) => {
              event.preventDefault();
              void savePreset();
            }}
          >
            <TextInput
              id='summaryPresetName'
              size='sm'
              labelText={t('settingsPresetName')}
              hideLabel
              placeholder={t('settingsPresetName')}
              maxLength={60}
              value={presetName}
              onChange={(event) => setPresetName(event.currentTarget.value)}
            />
            <Button
              type='submit'
              size='sm'
              kind='primary'
              disabled={!presetName.trim() || samplingInvalid || savingPreset}
            >
              {t('settingsPresetSave')}
            </Button>
            <Button type='button' size='sm' kind='ghost' onClick={() => setSaveAsOpen(false)}>
              {t('cancel')}
            </Button>
          </form>
        )}
      </div>
    </div>
  );

  const renderConfigureStep = () => (
    <div className='vsum-config'>
      <div className='vsum-grid2'>
        <TextInput
          ref={videoLabelRef}
          onChange={(ev) => setSummaryName(ev.currentTarget.value)}
          labelText={t('summaryTitle')}
          helperText={t('videoSummaryinfo')}
          id='summaryname'
          value={summaryName || ''}
        />
        <TextInput
          labelText={t('customVideoTags')}
          // Summaries are searchable only in unified mode; elsewhere tags just label the video.
          helperText={t(searchIndexKind() === 'captions' ? 'videoTagsinfo' : 'summaryTagsinfo')}
          onChange={(ev) => SetVideoTags(ev.currentTarget.value)}
          id='videoTags'
          placeholder={t('summaryTagsPlaceholder')}
          value={videoTags || ''}
        />
      </div>
      {suggestedTags && suggestedTags.length > 0 && (
        <MultiSelect
          items={suggestedTags}
          itemToString={(item) => (item ? item : '')}
          selectedItems={selectedTags}
          onChange={(data) => {
            if (data.selectedItems) {
              setSelectedTags(data.selectedItems);
            }
            shouldKeepTagsMenuOpenRef.current = true;
            setTagsMenuOpen(true);
          }}
          id='availabel-tags-selector'
          label={t('availableVideoTags')}
          titleText={t('availableVideoTags')}
          hideLabel
          onMenuChange={(open) => {
            if (!open && shouldKeepTagsMenuOpenRef.current) {
              shouldKeepTagsMenuOpenRef.current = false;
              setTagsMenuOpen(true);
              return;
            }
            shouldKeepTagsMenuOpenRef.current = false;
            setTagsMenuOpen(open);
          }}
          open={tagsMenuOpen}
          sortItems={() => suggestedTags}
        />
      )}

      {renderPresetCallout()}

      <Accordion align='start' className='vsum-accordion'>
        <AccordionItem
          title={t('summarySamplingTitle')}
          open={accordionOpen.ingestion}
          onHeadingClick={() => setAccordionOpen((prev) => ({ ...prev, ingestion: !prev.ingestion }))}
        >
          <div className='vsum-acc-body'>
            <div className='vset-fields'>
              <IntField
                id='chunkDuration'
                label={t('settingsChunkDuration')}
                value={chunkDuration}
                min={effectiveLimits.chunkDurationMin}
                max={limits ? effectiveLimits.chunkDurationMax : undefined}
                helper={
                  chunkEstimate && videoDuration
                    ? t('summaryChunkEstimate', { count: chunkEstimate, length: formatDuration(videoDuration) })
                    : t('settingsChunkDurationHelp')
                }
                error={samplingError('chunkDuration')}
                onChange={setChunkDuration}
              />
              <IntField
                id='sampleFrame'
                label={t('FramePerChunkLabel')}
                value={sampleFrame}
                min={effectiveLimits.samplingFrameMin}
                max={effectiveLimits.multiFrame}
                helper={t('settingsSamplingFrameHelp')}
                error={samplingError('samplingFrame')}
                onChange={setSampleFrame}
              />
              <IntField
                id='overrideMultiFrame'
                label={t('settingsFrameOverlap')}
                value={frameOverlap}
                min={0}
                max={effectiveLimits.multiFrame}
                helper={t('settingsFrameOverlapHelp', { max: effectiveLimits.multiFrame })}
                error={samplingError('frameOverlap')}
                onChange={setFrameOverlap}
              />
              <div className='vset-readonly'>
                <span className='cds--label'>{t('settingsMultiFrame')}</span>
                <b id='overrideOverlap'>
                  {Number.isFinite(calculatedMultiFrame) ? calculatedMultiFrame : '–'} / {effectiveLimits.multiFrame}
                </b>
                <span className='vss-help'>{t('summaryMultiFrameHelp')}</span>
              </div>
            </div>
            <PipelineChoice
              name='evam-pipeline'
              legend={t('settingsPipeline')}
              options={pipelines}
              value={sampling.evamPipeline}
              onChange={setSelectedEvamPipeline}
            />
          </div>
        </AccordionItem>
        {systemConfig?.meta?.defaultAudioModel && (
          <AccordionItem
            title={t('settingsAudio')}
            open={accordionOpen.audio}
            onHeadingClick={() => setAccordionOpen((prev) => ({ ...prev, audio: !prev.audio }))}
          >
            <div className='vsum-acc-body'>
              <SwitchField
                id='audiocheckBox'
                label={t('settingsAudioEnabled')}
                help={t('settingsAudioEnabledHelp')}
                checked={audio}
                onChange={setAudio}
              />
              {audio && (
                <Select
                  id='audioModelsSelector'
                  labelText={t('AudioModels')}
                  helperText={t('AudioModelsInfo')}
                  value={selectedAudioModel}
                  onChange={(e) => setSelectedAudioModel(e.target.value)}
                >
                  {systemConfig.meta.audioModels.map((option: { display_name: string; model_id: string }) => (
                    <SelectItem key={option.model_id} text={option.display_name} value={option.model_id} />
                  ))}
                </Select>
              )}
              {audio && (
                <SwitchField
                  id='useAudioSummaryCheckbox'
                  label={t('settingsAudioFullTranscript')}
                  help={produceFinalSummary ? t('UseAudioSummaryInfo') : t('AudioSummaryDisabledHint')}
                  checked={produceFinalSummary ? useAudioSummary : false}
                  disabled={!produceFinalSummary}
                  onChange={setUseAudioSummary}
                />
              )}
            </div>
          </AccordionItem>
        )}
        {systemConfig && (
          <AccordionItem
            title={
              <span className='vsum-acc-title'>
                {t('PromptSettings')}
                <span className='vlib-count'>
                  {editedPrompts.length > 0
                    ? t('summaryPromptsEdited', { count: editedPrompts.length })
                    : t('summaryPresetDefaults')}
                </span>
              </span>
            }
            open={accordionOpen.prompts}
            onHeadingClick={() => setAccordionOpen((prev) => ({ ...prev, prompts: !prev.prompts }))}
          >
            <div className='vsum-acc-body'>
              <PromptInput
                label={t('FramePrompt')}
                infoLabel={t('FramePromptInfo')}
                defaultVal={systemConfig.framePrompt}
                description={t('FramePromptDescription')}
                onChange={(newPrompt) => setFramePrompt(newPrompt)}
                reset={() => systemConfig && setFramePrompt(systemConfig.framePrompt)}
                opener='FRAME_PROMPT'
                prompt={framePrompt}
                editHeading={t('FramePromptEditing')}
              />
              <PromptInput
                label={t('SummaryPrompt')}
                infoLabel={t('SummaryPromptInfo')}
                defaultVal={systemConfig.summaryMapPrompt}
                description={t('SummaryPromptDescription')}
                onChange={(newPrompt) => setMapPrompt(newPrompt)}
                reset={() => systemConfig && setMapPrompt(systemConfig.summaryMapPrompt)}
                opener='MAP_PROMPT'
                prompt={mapPrompt}
                editHeading={t('SummaryPromptEditing')}
              />
              <PromptInput
                label={t('SummaryReducePrompt')}
                infoLabel={t('SummaryReducePromptInfo')}
                defaultVal={systemConfig.summaryReducePrompt}
                description={t('SummaryReducePromptDescription')}
                onChange={(newPrompt) => setReducePrompt(newPrompt)}
                reset={() => systemConfig && setReducePrompt(systemConfig.summaryReducePrompt)}
                editHeading={t('SummaryReducePromptEditing')}
                opener='REDUCE_PROMPT'
                prompt={reducePrompt}
              />
              <PromptInput
                label={t('SummarySinglePrompt')}
                infoLabel={t('SummarySinglePromptInfo')}
                defaultVal={systemConfig.summarySinglePrompt}
                description={t('SummarySinglePromptDescription')}
                onChange={(newPrompt) => setSingleReducePrompt(newPrompt)}
                reset={() => systemConfig && setSingleReducePrompt(systemConfig.summarySinglePrompt)}
                editHeading={t('SummarySinglePromptEditing')}
                opener='SINGLE_PROMPT'
                prompt={singleReducePrompt}
              />
            </div>
          </AccordionItem>
        )}
      </Accordion>

      <div className='vsum-final'>
        <SwitchField
          id='produceFinalSummaryCheckbox'
          label={t('settingsFinalSummary')}
          help={t('settingsFinalSummaryHelp')}
          checked={produceFinalSummary}
          onChange={setProduceFinalSummary}
        />
        {infoToggletip(t('ProduceFinalSummaryInfo'))}
      </div>
    </div>
  );

  const modelLine = models
    .filter(
      (model) =>
        model.model &&
        (model.role === 'captioning' ||
          model.role === 'summarization' ||
          (model.role === 'detection' && sampling.evamPipeline === EVAMPipelines.OBJECT_DETECTION)),
    )
    .map((model) => `${t(`settingsRole_${model.role}`)}: ${model.model}${model.device ? ` (${model.device})` : ''}`);

  const tagList = mergeTagInputs(videoTags, selectedTags);

  const renderReviewStep = () => (
    <div className='vsum-review'>
      <div className='vsum-review__video'>
        <VideoThumb url={safeVideoPreviewUrl} large active={open} />
        <div className='vsum-review__meta'>
          <span className='vss-help'>{t('summaryTitle')}</span>
          <h4>{summaryName}</h4>
          <span className='vss-help'>
            {selectedFile ? `${selectedFile.name} · ${formatBytes(selectedFile.size)}` : selectedName}
            {videoDuration ? ` · ${formatDuration(videoDuration)}` : ''}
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
        <div>
          <dt>{t('summaryReviewChunks')}</dt>
          <dd>
            {t('summaryReviewChunksValue', {
              chunk: chunkDuration,
              frames: sampleFrame,
              overlap: frameOverlap,
            })}
            {chunkEstimate ? ` → ${t('summaryReviewChunkCount', { count: chunkEstimate })}` : ''}
          </dd>
        </div>
        <div>
          <dt>{t('settingsPipeline')}</dt>
          <dd>{pipelineName(sampling.evamPipeline)}</dd>
        </div>
        {systemConfig?.meta?.defaultAudioModel && (
          <div>
            <dt>{t('settingsAudio')}</dt>
            <dd>
              {audio
                ? `${selectedAudioModel || systemConfig.meta.defaultAudioModel}${
                    produceFinalSummary && useAudioSummary ? ` · ${t('summaryReviewFullTranscript')}` : ''
                  }`
                : t('stateOff')}
            </dd>
          </div>
        )}
        <div>
          <dt>{t('PromptSettings')}</dt>
          <dd>
            {editedPrompts.length > 0
              ? `${t('summaryPromptsEdited', { count: editedPrompts.length })}: ${editedPrompts.join(', ')}`
              : t('summaryPresetDefaults')}
          </dd>
        </div>
        <div>
          <dt>{t('ProduceFinalSummary')}</dt>
          <dd>{produceFinalSummary ? t('yes') : t('no')}</dd>
        </div>
        {modelLine.length > 0 && (
          <div>
            <dt>{t('settingsModels')}</dt>
            <dd>
              {modelLine.map((line) => (
                <span key={line} className='vsum-table__line'>
                  {line}
                </span>
              ))}
            </dd>
          </div>
        )}
      </dl>

      <div className='vsum-callout'>
        <Time size={16} aria-hidden='true' />
        <span>
          {chunkEstimate
            ? t('summaryReviewCalloutCount', { count: chunkEstimate, frames: chunkEstimate * sampleFrame })
            : t('summaryReviewCallout')}
        </span>
      </div>

      {uploadErrorMessage && (
        <div className='vsum-error' role='alert'>
          <strong>{uploadErrorMessage}</strong>
          {uploadErrorMessage === t('OnlyStreamableMp4')
            ? streamableHelp
            : uploadErrorMessage.toLowerCase().includes('batch size') && <div>{t('BatchSizeHelpText')}</div>}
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
        <p className='vsum-subtitle'>{t('summaryDialogSubtitle')}</p>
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
        {step === 1 && renderConfigureStep()}
        {step === 2 && renderReviewStep()}
      </ModalBody>
      <ModalFooter className='vsum-footer'>
        {step === 0 ? (
          <>
            <Button
              kind='secondary'
              onClick={() => {
                void resetForm();
                if (onClose) {
                  onClose();
                }
              }}
            >
              {t('cancel')}
            </Button>
            <Button
              kind='primary'
              renderIcon={ArrowRight}
              disabled={!selectedFile && !selectedExistingVideo}
              onClick={() => setStep(1)}
            >
              {t('Next', 'Next')}
            </Button>
          </>
        ) : step === 1 ? (
          <>
            <Button
              kind='secondary'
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
              disabled={samplingInvalid || !summaryName.trim()}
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
              renderIcon={MagicWand}
              disabled={uploading || processing || (!selectedFile && !selectedExistingVideo) || uploadError}
              onClick={triggerSummary}
            >
              {uploading ? t('uploadingVideoState') : t('CreateSummaryStart')}
            </Button>
          </>
        )}
      </ModalFooter>
    </>
  );
}
