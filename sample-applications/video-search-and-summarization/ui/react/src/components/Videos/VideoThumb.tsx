// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { FC, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useInView } from '../../hooks/useInView';

export interface VideoThumbProps {
  url: string | null;
  large?: boolean;
  /** False while the thumbnail sits in a closed dialog, so it holds no player. */
  active?: boolean;
}

const PreviewUnavailable = () => {
  const { t } = useTranslation();
  return <span className='vlib-thumb__placeholder'>{t('videoPreviewUnavailable')}</span>;
};

const Preview: FC<{ url: string }> = ({ url }) => {
  const [failed, setFailed] = useState(false);
  return failed ? (
    <PreviewUnavailable />
  ) : (
    <video
      src={`${url}#t=0.5`}
      preload='metadata'
      muted
      playsInline
      tabIndex={-1}
      aria-hidden='true'
      onError={() => setFailed(true)}
    />
  );
};

/** Poster frame taken from the video itself; there are no stored thumbnails yet. */
const VideoThumb: FC<VideoThumbProps> = ({ url, large, active = true }) => {
  const ref = useRef<HTMLSpanElement>(null);
  const inView = useInView(ref);

  return (
    <span ref={ref} className={`vlib-thumb${large ? ' vlib-thumb--lg' : ''}`}>
      {active && inView && (url ? <Preview key={url} url={url} /> : <PreviewUnavailable />)}
    </span>
  );
};

export default VideoThumb;
