// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Maximize, Minimize } from '@carbon/icons-react';
import { FC, RefObject, useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useAppSelector } from '../../redux/store';
import { PEAK_TOLERANCE_S, projectBox, ResultDetection } from './detection';
import './DetectionOverlay.scss';

interface VideoGeometry {
  natural: { width: number; height: number };
  element: { width: number; height: number };
  offset: { left: number; top: number };
  fit: 'contain' | 'cover';
  time: number;
}

const readGeometry = (video: HTMLVideoElement): VideoGeometry => {
  const fit = typeof window !== 'undefined' ? window.getComputedStyle(video).objectFit : '';
  return {
    natural: { width: video.videoWidth, height: video.videoHeight },
    element: { width: video.clientWidth, height: video.clientHeight },
    offset: { left: video.offsetLeft, top: video.offsetTop },
    fit: fit === 'cover' ? 'cover' : 'contain',
    time: video.currentTime,
  };
};

export interface DetectionOverlayProps {
  videoRef: RefObject<HTMLVideoElement | null>;
  detection: ResultDetection | null;
  /** Re-binds to the video when it is (re)mounted, e.g. a tile scrolling into view. */
  active?: boolean;
}

const ResultFullscreen: FC<Pick<DetectionOverlayProps, 'videoRef' | 'active'> & { highlight: boolean }> = ({
  videoRef,
  active,
  highlight,
}) => {
  const { t } = useTranslation();
  const [fullscreen, setFullscreen] = useState(false);
  const ownFullscreen = active && typeof document !== 'undefined' && document.fullscreenEnabled === true;

  const toggleFullscreen = useCallback(() => {
    const host = videoRef.current?.parentElement;
    if (!host) return;
    const request = document.fullscreenElement === host ? document.exitFullscreen() : host.requestFullscreen();
    request.catch(() => undefined);
  }, [videoRef]);

  useEffect(() => {
    const video = videoRef.current;
    if (!ownFullscreen || !video?.parentElement) return undefined;
    const host = video.parentElement;
    video.setAttribute('controlslist', 'nofullscreen');
    const onDoubleClick = (event: MouseEvent) => {
      event.preventDefault();
      toggleFullscreen();
    };
    const onFullscreenChange = () => setFullscreen(document.fullscreenElement === host);
    video.addEventListener('dblclick', onDoubleClick);
    document.addEventListener('fullscreenchange', onFullscreenChange);
    return () => {
      video.removeAttribute('controlslist');
      video.removeEventListener('dblclick', onDoubleClick);
      document.removeEventListener('fullscreenchange', onFullscreenChange);
    };
  }, [videoRef, ownFullscreen, toggleFullscreen]);

  if (!ownFullscreen) return null;

  const label = t(fullscreen ? 'detectionExitFullscreen' : highlight ? 'detectionFullscreen' : 'videoFullscreen');
  return (
    <button
      type='button'
      className='vss-det-fullscreen'
      data-testid='detection-fullscreen'
      aria-label={label}
      aria-pressed={fullscreen}
      title={label}
      onClick={toggleFullscreen}
    >
      {fullscreen ? <Minimize size={16} /> : <Maximize size={16} />}
    </button>
  );
};

/** Renders the peak-frame highlight and the shared fullscreen control beside the video. */
export const DetectionOverlay: FC<DetectionOverlayProps> = ({ videoRef, detection, active = true }) => {
  const { t } = useTranslation();
  const enabled = useAppSelector((state) => state.ui?.showDetections ?? true);
  const [geometry, setGeometry] = useState<VideoGeometry | null>(null);

  useEffect(() => {
    const video = videoRef.current;
    if (!enabled || !active || !detection || !video) return undefined;
    const update = () => setGeometry(readGeometry(video));
    const events = ['loadedmetadata', 'loadeddata', 'timeupdate', 'seeking', 'seeked', 'resize'];
    events.forEach((name) => video.addEventListener(name, update));
    const observer = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(update) : null;
    observer?.observe(video);
    update();
    return () => {
      events.forEach((name) => video.removeEventListener(name, update));
      observer?.disconnect();
    };
  }, [videoRef, detection, enabled, active]);

  const fullscreenControl = (
    <ResultFullscreen videoRef={videoRef} active={active} highlight={enabled && detection?.kind === 'object'} />
  );
  if (!enabled || !detection) return <>{fullscreenControl}</>;

  const rect =
    detection.kind === 'object' && geometry
      ? projectBox(detection.box, geometry.natural, geometry.element, geometry.fit)
      : null;
  const atPeak = geometry !== null && Math.abs(geometry.time - detection.peakTime) <= PEAK_TOLERANCE_S;

  const chipText =
    detection.kind === 'object'
      ? [
          detection.label || t('detectionObject'),
          detection.confidence !== null ? `${Math.round(detection.confidence * 100)}%` : null,
        ]
          .filter(Boolean)
          .join(' · ')
      : t('detectionSceneMatch');
  const jumpLabel = t('detectionJump', { match: chipText });

  const jumpToPeak = () => {
    const video = videoRef.current;
    if (!video) return;
    video.pause();
    video.currentTime = detection.peakTime;
  };

  return (
    <>
      {fullscreenControl}
      {rect && geometry && (
        <span
          className={`vss-det-box${atPeak ? ' is-visible' : ''}`}
          data-testid='detection-box'
          aria-hidden='true'
          style={{
            left: geometry.offset.left + rect.left,
            top: geometry.offset.top + rect.top,
            width: rect.width,
            height: rect.height,
          }}
        />
      )}
      <button
        type='button'
        className={`vss-det-chip vss-det-chip--${detection.kind}`}
        data-testid='detection-chip'
        aria-label={jumpLabel}
        title={jumpLabel}
        onClick={jumpToPeak}
      >
        {chipText}
      </button>
    </>
  );
};

export default DetectionOverlay;
