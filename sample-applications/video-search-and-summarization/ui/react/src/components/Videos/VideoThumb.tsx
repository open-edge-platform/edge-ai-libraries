// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { FC, useRef } from 'react';
import { useInView } from '../../hooks/useInView';

export interface VideoThumbProps {
  url: string | null;
  large?: boolean;
  /** False while the thumbnail sits in a closed dialog, so it holds no player. */
  active?: boolean;
}

/** Poster frame taken from the video itself; there are no stored thumbnails yet. */
const VideoThumb: FC<VideoThumbProps> = ({ url, large, active = true }) => {
  const ref = useRef<HTMLSpanElement>(null);
  const inView = useInView(ref);

  return (
    <span ref={ref} className={`vlib-thumb${large ? ' vlib-thumb--lg' : ''}`} aria-hidden='true'>
      {url && active && inView && <video src={`${url}#t=0.5`} preload='metadata' muted playsInline tabIndex={-1} />}
    </span>
  );
};

export default VideoThumb;
