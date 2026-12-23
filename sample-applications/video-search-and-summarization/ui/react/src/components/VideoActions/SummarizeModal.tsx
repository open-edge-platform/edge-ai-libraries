// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Modal } from '@carbon/react';
import { FC } from 'react';
import styled from 'styled-components';
import VideoSummarizeFlow from './VideoSummarizeFlow';
import { useTranslation } from 'react-i18next';
import { Video } from '../../redux/video/video';

export interface SummarizeModalProps {
  open: boolean;
  onClose: () => void;
  /** Preselects an existing video, e.g. when started from the Videos page. */
  initialVideo?: Video | null;
}

/** Dialog shell shared by the New summary and Index Video for Search flows. */
export const FlowModal = styled(Modal)`
  z-index: 8000 !important;

  /*
   * One height for every step keeps the footer buttons under the cursor;
   * longer steps scroll inside the body instead of resizing the dialog.
   */
  & .cds--modal-container {
    z-index: 8000 !important;
    block-size: min(60rem, calc(100vh - 4rem));
    max-block-size: none;
  }

  & .cds--modal .cds--modal-content {
    padding-block: 1rem !important;
  }

  & .cds--modal-content {
    padding-block: 1rem !important;
  }

  & .cds--modal .cds--modal-footer {
    margin-block: 1rem 2rem !important;
  }

  & .cds--modal-header__heading {
    font-size: 1.2rem;
    padding-bottom: 0.5rem;
  }

  & .cds--modal-container--sm .cds--modal-content > p,
  & .cds--modal-container--sm .cds--modal-content__regular-content {
    padding-inline-end: 0;
    width: 90%;
    margin: auto;
  }

  & .cds--modal-scroll-content {
    mask-image: none;
  }

  /*
   * A passive modal wraps the flow's own ModalBody and ModalFooter in a second
   * scrolling .cds--modal-content. Keep that wrapper fixed so the flow's
   * ModalBody is the only scroll area and the footer stays pinned.
   */
  & .cds--modal-container > .cds--modal-content {
    flex: 1 1 auto;
    display: flex;
    flex-direction: column;
    min-block-size: 0;
    overflow: hidden;
  }

  & .cds--modal-container > .cds--modal-content > .cds--modal-content {
    flex: 1 1 auto;
    min-block-size: 0;
    overflow-y: auto;
  }

  & .cds--modal-container > .cds--modal-content > .cds--modal-footer {
    flex: none;
  }

  & .cds--modal-scroll-content > *:last-child {
    margin-block-end: 0;
  }
`;

const SummarizeModal: FC<SummarizeModalProps> = ({ open, onClose, initialVideo }) => {
  const { t } = useTranslation();

  return (
    <FlowModal open={open} onRequestClose={onClose} modalHeading={t('newSummaryTitle')} passiveModal={true} size='lg'>
      <VideoSummarizeFlow onClose={onClose} initialVideo={initialVideo} open={open} />
    </FlowModal>
  );
};

export default SummarizeModal;
