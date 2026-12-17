// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { FC, useEffect, useState } from 'react';
import { useAppDispatch, useAppSelector } from '../../redux/store';
import { SummaryActions, SummarySelector } from '../../redux/summary/summarySlice';
import styled from 'styled-components';
import { useTranslation } from 'react-i18next';
import { EVAMPipelines, StateActionStatus, SystemConfigWithMeta, UIState } from '../../redux/summary/summary';
import {
  Button,
  IconButton,
  InlineNotification,
  Modal,
  ModalBody,
  Tag,
  Toggletip,
  ToggletipButton,
  ToggletipContent,
} from '@carbon/react';

import { Add, Renew, Download, Headphones, Information, Report } from '@carbon/icons-react';
import axios from 'axios';
import ChunksContainer from './ChunksContainer';
import { socket } from '../../socket';
import { APP_URL } from '../../config';
import StatusTag, { statusClassLabel, statusClassName } from './StatusTag';
import Markdown from 'react-markdown';
import { VideoChunkActions } from '../../redux/summary/videoChunkSlice';
import { VideoFramesAction, VideoFrameSelector } from '../../redux/summary/videoFrameSlice';
import { processMD, downloadTextFile, formatDateForFilename, sanitizeFilename } from '../../utils/util';
import { videosSelector } from '../../redux/video/videoSlice';
import { notify, NotificationSeverity } from '../Notification/notify.ts';
import SummarizeModal from '../VideoActions/SummarizeModal';

export interface SummaryProps {}

const SummaryWrapper = styled.div`
  height: 100%;
  width: 100%;
  overflow-x: hidden;
  overflow-y: auto;
  padding: 0 1.5rem 1.5rem;
  display: flex;
  flex-flow: column nowrap;
  background-color: var(--oep-page);
  & > * {
    width: 100%;
  }
`;

const SummaryContainer = styled.div`
  margin-top: 1rem;
  width: 100%;
  border: 1px solid var(--oep-border);
  border-radius: var(--oep-radius);
  background-color: var(--oep-background);
  box-shadow: var(--oep-shadow-sm);
  padding: 1.5rem;

  section {
    display: flex;
    flex-flow: row nowrap;
    align-items: center;
    justify-content: space-between;
    gap: 0.5rem;
    margin-bottom: 1rem;

    h3 {
      margin: 0;
      line-height: 1.5rem;
      font-size: 1.125rem;
      font-weight: 600;
    }

    .left-section {
      display: flex;
      align-items: center;
      gap: 0.75rem;
      flex: 1;
    }
  }

  .summary-title {
    display: flex;
    flex-flow: row nowrap;
    align-items: center;
    jsutify-content: flex-start;
  }
`;

const SummaryTitle = styled.div`
  position: sticky;
  top: 0;
  display: flex;
  flex-flow: row nowrap;
  align-items: center;
  z-index: 20;
  justify-content: flex-start;
  border: 1px solid var(--oep-border);
  border-radius: var(--oep-radius);
  box-shadow: var(--oep-shadow-sm);
  padding: 1.5rem;
  height: 16rem;
  margin-top: 1.5rem;
  background-color: var(--oep-background);
  .video-container {
    flex: 0 0 auto;
    max-width: 40%;
    overflow: hidden;
    height: 100%;
    border-radius: var(--oep-radius-sm);
    background-color: var(--oep-video-background);
    .video {
      height: 100%;
      width: 100%;
      object-fit: contain;
    }
  }
  .info-container {
    flex: 1 1 0%;
    min-width: 0;
    height: 100%;
    overflow-y: auto;
    overflow-x: hidden;
    padding: 0 1rem;
    .title-container {
      /* Actions wrap under a long title in a narrow card; the gaps keep them off the status pills. */
      display: flex;
      flex-flow: row wrap;
      align-items: flex-start;
      gap: 0.5rem;
      margin-bottom: 0.75rem;
      h2.label {
        flex: 0 1 auto;
        min-width: 0;
        margin-right: 0.5rem;
        font-size: 1.375rem;
        line-height: 2rem;
        overflow-wrap: break-word;
      }
      & > :not(h2) {
        flex: none;
      }
      .cds--btn--ghost,
      .cds--toggletip-button {
        display: inline-grid;
        place-items: center;
        width: 2rem;
        height: 2rem;
        min-height: 2rem;
        padding: 0;
        border: 1px solid var(--oep-input);
        border-radius: var(--oep-radius-sm);
        background: var(--oep-background);
      }
      .cds--toggletip-button svg {
        fill: var(--oep-foreground);
      }
      .cds--btn--ghost:hover,
      .cds--toggletip-button:hover {
        background-color: var(--oep-inverse);
        color: var(--oep-inverse-foreground);
      }
      .cds--btn--ghost:hover svg,
      .cds--toggletip-button:hover svg {
        fill: var(--oep-inverse-foreground);
      }
      .models-info .cds--toggletip-content {
        max-height: min(28rem, 70vh);
        overflow-y: auto;
        h5 {
          margin-bottom: 0.25rem;
        }
        ul {
          margin-bottom: 0.75rem;
        }
        hr {
          width: 100%;
          border: 0;
          border-top: 1px solid currentColor;
          opacity: 0.3;
        }
      }
    }
    .status-container {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.25rem;
    }
  }
`;

const NothingSelected = styled.div`
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.5rem;
  padding: 4rem 1rem;
  text-align: center;

  h2 {
    font-family: var(--oep-font-sans);
    font-size: 1.125rem;
    font-weight: 600;
  }

  p {
    max-width: 28rem;
    color: var(--oep-muted-foreground);
  }

  .summary-empty__icon {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 3rem;
    height: 3rem;
    border-radius: 50%;
    background: var(--oep-primary-tint);
    color: var(--oep-primary);
  }

  .cds--btn {
    margin-top: 0.5rem;
  }
`;

const StyledMessage = styled.div`
  font-size: 1rem;
  padding: 0 1rem;
  white-space: normal;
  word-break: break-word;
  width: 100%;
  line-height: 1.8;
  code {
    white-space: break-spaces;
  }
`;

const DownloadButton = styled.button`
  background-color: var(--oep-primary);
  color: var(--oep-primary-foreground);
  border: 1px solid var(--oep-primary);
  border-radius: var(--oep-radius-sm);
  padding: 0.5rem;
  margin: 0;
  font-size: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  width: 2rem;
  height: 2rem;
  position: relative;
  transition: all 0.2s ease-in-out;
  box-shadow: var(--oep-shadow-sm);

  &:hover {
    background-color: var(--oep-primary-hover);
    border-color: var(--oep-primary-hover);
    box-shadow: var(--oep-shadow-md);
    transform: translateY(-1px);
  }

  &:hover::after {
    content: attr(data-tooltip);
    position: absolute;
    top: 50%;
    right: calc(100% + 0.5rem);
    transform: translateY(-50%);
    background-color: var(--oep-inverse);
    color: var(--oep-inverse-foreground);
    padding: 0.375rem 0.75rem;
    border-radius: var(--oep-radius-sm);
    font-size: 0.75rem;
    white-space: nowrap;
    z-index: 1000;
    box-shadow: var(--oep-shadow-sm);
  }

  &:active {
    background-color: var(--oep-primary-active);
    transform: translateY(0);
    box-shadow: var(--oep-shadow-sm);
  }

  svg {
    width: 1.125rem;
    height: 1.125rem;
    fill: var(--oep-primary-foreground);
  }
`;
export const Summary: FC = () => {
  const { t } = useTranslation();

  const dispatch = useAppDispatch();
  const { selectedSummary, sidebarSummaries } = useAppSelector(SummarySelector);
  const { getVideoUrl, videos } = useAppSelector(videosSelector);
  const { frameSummaries, frameSummaryStatusCount } = useAppSelector(VideoFrameSelector);

  const [systemConfig, setSystemConfig] = useState<SystemConfigWithMeta>();
  const [showAudioSummaryModal, setShowAudioSummaryModal] = useState(false);
  const [showSummarizeModal, setShowSummarizeModal] = useState(false);

  const selectedStateId = selectedSummary?.stateId;

  // Keyed on the id: the summary object changes on every status update, and
  // re-running this would re-join the room and refetch config each time.
  useEffect(() => {
    if (selectedStateId) {
      getConfig();
      socket.emit('join', selectedStateId);

      const eventName = `summary:sync/${selectedStateId}`;

      const onSummarySync = (data: UIState) => {
        applyStateSync(data);
      };

      socket.on(eventName, onSummarySync);

      // Chunks that arrived while another summary was open are not in the store yet.
      void loadChunksAndFrames(selectedStateId);

      return () => {
        socket.off(eventName, onSummarySync);
      };
    }
  }, [selectedStateId]);

  const getConfig = async () => {
    const res = await axios.get<SystemConfigWithMeta>(`${APP_URL}/app/config`);
    if (res.data) {
      setSystemConfig(res.data);
    }
  };

  const renderNoItemsSelected = () => {
    const hasSummaries = sidebarSummaries.length > 0;
    return (
      <NothingSelected data-testid='summary-empty'>
        <span className='summary-empty__icon'>
          <Report size={24} aria-hidden='true' />
        </span>
        <h2>{t(hasSummaries ? 'summarySelectTitle' : 'summaryEmptyTitle')}</h2>
        <p>{t(hasSummaries ? 'summarySelectBody' : 'summaryEmptyBody')}</p>
        <Button kind='primary' size='md' renderIcon={Add} onClick={() => setShowSummarizeModal(true)}>
          {t('CreateSummary')}
        </Button>
      </NothingSelected>
    );
  };

  /** Merge-only, so a late snapshot cannot remove chunks or frames a socket event already added. */
  const mergeChunksAndFrames = (data: UIState) => {
    if (data.chunks.length > 0) {
      dispatch(
        VideoChunkActions.addChunks(
          data.chunks.map((curr) => ({
            ...curr,
            stateId: data.stateId,
          })),
        ),
      );
    }

    if (data.frames.length > 0) {
      dispatch(
        VideoFramesAction.addFrames(
          data.frames.map((curr) => ({
            ...curr,
            stateId: data.stateId,
          })),
        ),
      );
    }
  };

  // Chunks and frames for every summary arrive on the per-chunk event in App.
  const applyStateSync = (data: UIState) => {
    if (data.frameSummaries.length > 0) {
      for (const frameSummary of data.frameSummaries) {
        dispatch(VideoFramesAction.updateFrameSummary(frameSummary));
      }
    }

    dispatch(SummaryActions.updateSummaryData(data));
  };

  const handleSummaryData = (data: UIState) => {
    mergeChunksAndFrames(data);
    applyStateSync(data);
  };

  const fetchState = async (stateId: string): Promise<UIState | null> => {
    try {
      const response = await axios.get<UIState>(`${APP_URL}/states/${stateId}`);
      return response.data ?? null;
    } catch (error) {
      console.log(error);
      return null;
    }
  };

  const loadChunksAndFrames = async (stateId: string) => {
    const data = await fetchState(stateId);
    if (data) {
      mergeChunksAndFrames(data);
    }
  };

  const refetchSummary = async (stateId: string) => {
    const data = await fetchState(stateId);
    if (data) {
      handleSummaryData(data);
    }
  };

  const handleDownloadAudioSummary = () => {
    if (!selectedSummary?.audioTranscriptSummary) return;
    const videoName = sanitizeFilename(selectedSummary.title);
    const dateStr = formatDateForFilename(new Date());
    const filename = `audio_summary_${videoName}_${dateStr}.md`;
    downloadTextFile(selectedSummary.audioTranscriptSummary, filename);
  };

  const handleDownloadFinalSummary = () => {
    if (!selectedSummary || !selectedSummary.summary?.trim()) return;

    try {
      const now = new Date();
      const timestamp = now.toLocaleString();
      const dateStr = formatDateForFilename(now);

      // Get upload timestamp from videos list
      const video = videos.find((v: { videoId: string }) => v.videoId === selectedSummary.videoId);
      const uploadTimestamp = video?.createdAt ? new Date(video.createdAt).toLocaleString() : 'N/A';

      // Markdown format with proper headers
      let content = `# VIDEO SUMMARY EXPORT\n\n`;

      content += `## METADATA\n\n`;
      content += `| Property | Value |\n`;
      content += `|----------|-------|\n`;
      content += `| Video Title | ${selectedSummary.title} |\n`;
      content += `| Video ID | ${selectedSummary.videoId} |\n`;
      content += `| Run ID | ${selectedSummary.stateId} |\n`;
      content += `| Upload Timestamp | ${uploadTimestamp} |\n`;
      content += `| Export Timestamp | ${timestamp} |\n`;
      content += `| Total Chunks | ${selectedSummary.chunksCount} |\n`;
      content += `| Total Frames | ${selectedSummary.framesCount} |\n`;
      content += `\n`;

      content += `## PIPELINE CONFIGURATION\n\n`;
      content += `| Setting | Value |\n`;
      content += `|---------|-------|\n`;
      content += `| Chunk Duration | ${selectedSummary.userInputs.chunkDuration}s |\n`;
      content += `| Sampling Frame | ${selectedSummary.userInputs.samplingFrame} |\n`;
      content += `| Frame Overlap | ${selectedSummary.systemConfig.frameOverlap} |\n`;
      content += `| Multi-Frame Batch Size | ${selectedSummary.systemConfig.multiFrame} |\n`;
      if (selectedSummary.systemConfig.evamPipeline) {
        content += `| Chunking Pipeline | ${selectedSummary.systemConfig.evamPipeline} |\n`;
      }
      if (selectedSummary.systemConfig.audioModel) {
        content += `| Audio Model | ${selectedSummary.systemConfig.audioModel} |\n`;
      }
      content += `\n`;

      content += `## INFERENCE MODELS\n\n`;
      content += `| Model Type | Model | Device |\n`;
      content += `|------------|-------|--------|\n`;
      if (selectedSummary.inferenceConfig?.objectDetection) {
        content += `| Object Detection | ${selectedSummary.inferenceConfig.objectDetection.model} | ${selectedSummary.inferenceConfig.objectDetection.device} |\n`;
      } else {
        content += `| Object Detection | Disabled | - |\n`;
      }
      if (selectedSummary.inferenceConfig?.imageInference) {
        content += `| VLM | ${selectedSummary.inferenceConfig.imageInference.model} | ${selectedSummary.inferenceConfig.imageInference.device} |\n`;
      }
      if (selectedSummary.inferenceConfig?.textInference) {
        content += `| LLM | ${selectedSummary.inferenceConfig.textInference.model} | ${selectedSummary.inferenceConfig.textInference.device} |\n`;
      }
      content += `\n`;

      content += `## PROCESSING STATUS\n\n`;
      content += `| Status Type | Value |\n`;
      content += `|-------------|-------|\n`;
      content += `| Video Chunking | ${selectedSummary.chunkingStatus.toUpperCase()} |\n`;
      content += `| Frame Summaries Complete | ${selectedSummary.frameSummaryStatus.complete} |\n`;
      content += `| Frame Summaries In Progress | ${selectedSummary.frameSummaryStatus.inProgress + selectedSummary.frameSummaryStatus.ready} |\n`;
      content += `| Video Summary Status | ${selectedSummary.videoSummaryStatus.toUpperCase()} |\n`;
      content += `\n`;

      content += `---\n\n`;
      content += `## FINAL SUMMARY\n\n`;
      content += processMD(selectedSummary.summary);
      content += `\n\n---\n\n`;
      content += `*Generated by Video Search and Summarization*\n`;

      // VSS_<videoName>_<runId>_<yyyyMMdd_HHmm>.md
      const videoName = sanitizeFilename(selectedSummary.title);
      const runId = sanitizeFilename(selectedSummary.stateId);
      const filename = `VSS_${videoName}_${runId}_${dateStr}.md`;

      downloadTextFile(content, filename);
      notify('Summary downloaded successfully', NotificationSeverity.SUCCESS, 3000);
    } catch (error) {
      console.error('Download error:', error);
      notify('Download failed. Click the download button to retry.', NotificationSeverity.ERROR, 5000);
    }
  };

  // A plain render function, not a nested component: a component defined here would be
  // a new type on every render, remounting the hero and closing the models popover.
  const renderSummaryHero = () => {
    const summaryData = selectedSummary!;
    const videoUrl = getVideoUrl(summaryData.videoId);
    // Simple ingestion runs no detection model, so the configured object
    // detection model must not be advertised for those pipelines. Fall back to
    // the reported inference config so summaries persisted before this
    // distinction existed still render their recorded model.
    const objectDetectionEnabled =
      summaryData.systemConfig.evamPipeline === EVAMPipelines.OBJECT_DETECTION ||
      !!summaryData.inferenceConfig?.objectDetection;
    return (
      <SummaryTitle>
        <div className='video-container'>
          {/* Keyed by URL: swapping a child <source> src does not reload the media. */}
          <video
            key={videoUrl ?? 'none'}
            className='video'
            controls
            src={videoUrl ?? undefined}
            data-testid='summary-video'
          />
        </div>

        <div className='info-container'>
          <div className='title-container'>
            <h2 className='label'>{summaryData.title}</h2>

            <Toggletip align='bottom' autoAlign className='models-info'>
              <ToggletipButton label={t('summaryModelsInfo')}>
                <Information />
              </ToggletipButton>
              <ToggletipContent>
                <h5 className='secondary bold'>Object Detection</h5>
                <ul>
                  <li>
                    {t('sampleRate', {
                      frames: summaryData.userInputs.samplingFrame,
                      interval: summaryData.userInputs.chunkDuration,
                      rate: (summaryData.userInputs.samplingFrame / summaryData.userInputs.chunkDuration).toFixed(2),
                    })}
                  </li>
                  {systemConfig?.meta.evamPipelines && (
                    <li>
                      {t('ChunkingPipeline', {
                        pipeline:
                          systemConfig.meta.evamPipelines.find(
                            (el) => el.value === summaryData.systemConfig.evamPipeline,
                          )?.name ?? 'N/A',
                      })}
                    </li>
                  )}
                  {objectDetectionEnabled ? (
                    <>
                      <li>
                        {t('aiModel', {
                          model: summaryData.inferenceConfig?.objectDetection?.model ?? 'N/A',
                        })}
                      </li>
                      <li>
                        {t('runningOn', {
                          device: summaryData.inferenceConfig?.objectDetection?.device ?? 'N/A',
                        })}
                      </li>
                    </>
                  ) : (
                    <li>{t('objectDetectionDisabled')}</li>
                  )}
                </ul>
                <hr />
                <h5 className='secondary bold'>Frame Captioning</h5>
                <ul>
                  <li>
                    {t('aiModel', {
                      model: summaryData.inferenceConfig?.imageInference?.model ?? 'N/A',
                    })}
                  </li>
                  <li>
                    {t('runningOn', {
                      device: summaryData.inferenceConfig?.imageInference?.device ?? 'N/A',
                    })}
                  </li>
                  <li>
                    {t('frameOverlap', {
                      overlap: summaryData.systemConfig.frameOverlap,
                    })}{' '}
                  </li>
                  <li>
                    {t('multiFrame', {
                      multiFrame: summaryData.systemConfig.multiFrame,
                    })}{' '}
                  </li>
                </ul>
                <hr />
                <h5 className='secondary bold'>Text Summarization</h5>
                <ul>
                  <li>
                    {t('aiModel', {
                      model: summaryData.inferenceConfig?.textInference?.model ?? 'N/A',
                    })}
                  </li>
                  <li>
                    {t('runningOn', {
                      device: summaryData.inferenceConfig?.textInference?.device ?? 'N/A',
                    })}
                  </li>
                </ul>
                {summaryData.systemConfig?.audioModel && (
                  <>
                    <h5 className='secondary bold'>Speech-to-Text</h5>
                    <ul>
                      <li>
                        {t('aiModel', {
                          model: summaryData.systemConfig.audioModel,
                        })}
                      </li>
                    </ul>
                  </>
                )}
              </ToggletipContent>
            </Toggletip>

            <IconButton
              label={t('SyncState')}
              align={'left'}
              size='sm'
              kind='ghost'
              onClick={() => {
                refetchSummary(summaryData.stateId);
              }}
            >
              <Renew />
            </IconButton>
          </div>

          <div className='status-container'>
            <StatusTag
              action={summaryData.videoChunkingStatus ?? summaryData.chunkingStatus}
              label={t('chunkingLabel')}
            />
            {summaryData.queuePosition ? (
              <Tag size='md' type='cool-gray'>
                {t('ingestQueuePosition', { position: summaryData.queuePosition })}
              </Tag>
            ) : null}
            {summaryData.audioStatus && summaryData.audioStatus !== StateActionStatus.NA && (
              <StatusTag action={summaryData.audioStatus} label={t('audioTranscriptionLabel')} />
            )}
            {(() => {
              const pendingCount = frameSummaryStatusCount.inProgress + frameSummaryStatusCount.ready;
              if (pendingCount > 0) {
                return (
                  <StatusTag
                    action={StateActionStatus.IN_PROGRESS}
                    label={t('chunkingSummaryLabel')}
                    count={pendingCount}
                  />
                );
              }
              if (frameSummaryStatusCount.complete > 0) {
                return (
                  <StatusTag
                    action={StateActionStatus.COMPLETE}
                    label={t('chunkingSummaryLabel')}
                    count={frameSummaryStatusCount.complete}
                  />
                );
              }
              return null;
            })()}
            {(frameSummaryStatusCount.error ?? 0) > 0 && (
              <StatusTag
                action={StateActionStatus.ERROR}
                label={t('chunkingSummaryLabel')}
                count={frameSummaryStatusCount.error}
              />
            )}

            {summaryData.audioTranscriptSummaryStatus &&
              summaryData.audioTranscriptSummaryStatus !== StateActionStatus.NA && (
                <StatusTag action={summaryData.audioTranscriptSummaryStatus} label={t('audioSummaryLabel')} />
              )}

            {summaryData.systemConfig?.produceFinalSummary !== false && (
              <StatusTag action={summaryData.videoSummaryStatus} label={t('summaryLabel')} />
            )}
          </div>
          {summaryData.lastError && (
            <InlineNotification
              kind='error'
              lowContrast
              hideCloseButton
              title={t('pipelineErrorTitle')}
              subtitle={summaryData.lastError}
            />
          )}
        </div>
      </SummaryTitle>
    );
  };

  const VideoSummaryContainer = () => {
    const summaryData = selectedSummary!;
    return (
      <>
        <Modal
          onRequestClose={() => setShowAudioSummaryModal(false)}
          open={showAudioSummaryModal}
          modalHeading={t('audioTranscriptSummaryHeading', { defaultValue: 'Audio Transcript Summary' })}
          passiveModal
        >
          <ModalBody>
            <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: '0.5rem' }}>
              <DownloadButton
                onClick={handleDownloadAudioSummary}
                data-tooltip={t('downloadAudioSummary', { defaultValue: 'Download Audio Summary' })}
              >
                <Download />
              </DownloadButton>
            </div>
            <StyledMessage>
              <Markdown>{processMD(summaryData.audioTranscriptSummary ?? '')}</Markdown>
            </StyledMessage>
          </ModalBody>
        </Modal>
        <SummaryContainer>
          <section>
            <div className='left-section'>
              <h3>
                {summaryData.systemConfig?.produceFinalSummary === false
                  ? t('chunkSummariesHeading', { defaultValue: 'Chunk Summaries' })
                  : 'Summary'}
              </h3>
              {summaryData.systemConfig?.produceFinalSummary !== false && (
                <Tag
                  size='md'
                  type={statusClassName[selectedSummary?.videoSummaryStatus ?? StateActionStatus.NA] as any}
                >
                  {t(statusClassLabel[selectedSummary?.videoSummaryStatus ?? StateActionStatus.NA])}
                </Tag>
              )}
            </div>
            <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
              {summaryData.audioTranscriptSummary && summaryData.audioTranscriptSummary.trim() !== '' && (
                <DownloadButton
                  onClick={() => setShowAudioSummaryModal(true)}
                  data-tooltip={t('viewAudioSummary', { defaultValue: 'View Audio Transcript Summary' })}
                >
                  <Headphones />
                </DownloadButton>
              )}
              {summaryData.summary && summaryData.summary.trim() !== '' && (
                <DownloadButton onClick={handleDownloadFinalSummary} data-tooltip={t('downloadFinalSummary')}>
                  <Download />
                </DownloadButton>
              )}
            </div>
          </section>

          <StyledMessage>
            {summaryData.systemConfig?.produceFinalSummary === false ? (
              (() => {
                const completedChunkSummaries = frameSummaries.filter(
                  (fs) => fs.status === StateActionStatus.COMPLETE && fs.summary,
                );
                return completedChunkSummaries.length > 0 ? (
                  <>
                    {completedChunkSummaries.map((fs, idx) => (
                      <div
                        key={fs.frameKey}
                        style={{
                          marginBottom: '1.5rem',
                          paddingBottom: '1rem',
                          borderBottom: '1px solid var(--cds-border-subtle)',
                        }}
                      >
                        <h4 style={{ margin: '0 0 0.5rem 0', color: 'var(--cds-text-secondary)' }}>
                          {t('chunkLabel', { defaultValue: 'Chunk' })} {idx + 1} - {t('Frames')} [{fs.startFrame}:
                          {fs.endFrame}]
                        </h4>
                        <Markdown>{processMD(fs.summary)}</Markdown>
                      </div>
                    ))}
                  </>
                ) : (
                  <p style={{ opacity: 0.6, fontStyle: 'italic' }}>
                    {t('chunkSummariesPending', { defaultValue: 'Chunk summaries are being generated...' })}
                  </p>
                );
              })()
            ) : (
              <Markdown>{processMD(summaryData.summary)}</Markdown>
            )}
          </StyledMessage>
        </SummaryContainer>
        {/* <ChunksContainer /> */}
      </>
    );
  };

  return (
    <>
      <SummaryWrapper>
        {!selectedSummary && renderNoItemsSelected()}

        {selectedSummary && (
          <>
            {renderSummaryHero()}
            <VideoSummaryContainer />
            <ChunksContainer />
          </>
        )}

        {/* {selectedSummary && JSON.stringify(selectedSummary.data)} */}
      </SummaryWrapper>
      {showSummarizeModal && <SummarizeModal open onClose={() => setShowSummarizeModal(false)} />}
    </>
  );
};

export default Summary;
