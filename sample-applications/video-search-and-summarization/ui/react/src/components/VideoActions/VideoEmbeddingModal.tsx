// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { FC } from 'react';
import VideoEmbeddingFlow from './VideoEmbeddingFlow';
import { useTranslation } from 'react-i18next';
import { FlowModal } from './SummarizeModal';

export interface VideoEmbeddingModalProps {
  open: boolean;
  onClose: () => void;
}

const VideoEmbeddingModal: FC<VideoEmbeddingModalProps> = ({ open, onClose }) => {
  const { t } = useTranslation();

  return (
    <FlowModal
      open={open}
      onRequestClose={onClose}
      modalHeading={t('CreateVideoEmbedding')}
      passiveModal={true}
      size='lg'
    >
      <VideoEmbeddingFlow onClose={onClose} open={open} />
    </FlowModal>
  );
};

export default VideoEmbeddingModal;
