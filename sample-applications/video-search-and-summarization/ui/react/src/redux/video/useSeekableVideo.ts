// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { RefObject, useEffect, useState } from 'react';

const MAX_RETRIES = 4;
const RETRY_BASE_MS = 800;

/**
 * Drives a `<video>` element's load + seek, with bounded auto-retry on load
 * failure. Returns true when the current source has exhausted its retries.
 *
 * The seek is driven by `loadedmetadata` because `load()` resets `currentTime`
 * and duration is unknown until the container is parsed.
 *
 * Retry rationale: a single failed fetch (a transient 404/5xx from object
 * storage, a presigned URL that is not ready yet, or a dropped connection)
 * otherwise leaves the tile black forever, because the effect dependencies
 * (`videoUrl` / `seekTime`) do not change, so nothing re-issues `load()`. On an
 * `error` we retry `load()` up to `MAX_RETRIES` times with linear backoff. A
 * successful load resets the budget so later transient drops are retried again.
 */
export const useSeekableVideo = (
  videoRef: RefObject<HTMLVideoElement | null>,
  videoUrl: string | null | undefined,
  seekTime: number,
  active = true,
): boolean => {
  const [load, setLoad] = useState({ url: videoUrl, failed: false });
  if (load.url !== videoUrl) {
    setLoad({ url: videoUrl, failed: false });
  }

  useEffect(() => {
    const videoEl = videoRef.current;
    if (!active || !videoEl || !videoUrl) return undefined;

    let retries = 0;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    let disposed = false;

    const clearRetry = () => {
      if (retryTimer !== undefined) {
        clearTimeout(retryTimer);
        retryTimer = undefined;
      }
    };

    const seekToTimestamp = () => {
      if (seekTime > 0 && Number.isFinite(videoEl.duration)) {
        videoEl.currentTime = Math.min(seekTime, Math.max(videoEl.duration - 0.1, 0));
      }
    };

    const handleLoaded = () => {
      clearRetry();
      retries = 0;
    };

    const handleError = () => {
      if (disposed || retryTimer !== undefined) return;
      if (retries >= MAX_RETRIES) {
        setLoad({ url: videoUrl, failed: true });
        return;
      }
      retries += 1;
      retryTimer = setTimeout(() => {
        retryTimer = undefined;
        if (disposed) return;
        videoEl.load();
      }, RETRY_BASE_MS * retries);
    };

    videoEl.addEventListener('loadedmetadata', seekToTimestamp);
    videoEl.addEventListener('loadeddata', handleLoaded);
    // Capture phase so errors dispatched at the child <source> element (which do
    // not bubble) are still observed on the <video> ancestor.
    videoEl.addEventListener('error', handleError, true);
    videoEl.load();

    return () => {
      disposed = true;
      clearRetry();
      videoEl.removeEventListener('loadedmetadata', seekToTimestamp);
      videoEl.removeEventListener('loadeddata', handleLoaded);
      videoEl.removeEventListener('error', handleError, true);
    };
  }, [videoRef, videoUrl, seekTime, active]);

  return load.url === videoUrl && load.failed;
};
