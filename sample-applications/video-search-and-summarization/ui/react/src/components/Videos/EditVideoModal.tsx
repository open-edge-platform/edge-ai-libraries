// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { InlineNotification, Modal, TextInput } from '@carbon/react';
import { FC, useEffect, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { FEATURE_SEARCH } from '../../config';
import { useAppDispatch, useAppSelector } from '../../redux/store';
import { Video } from '../../redux/video/video';
import { videoUpdate } from '../../redux/video/videoSlice';
import { FEATURE_STATE } from '../../utils/constant';
import { NotificationSeverity, notify } from '../Notification/notify';
import TagInput from './TagInput';
import { videoDisplayName } from './videoLibrary';

export interface EditVideoModalProps {
  video: Video | null;
  onClose: () => void;
}

const sameTags = (a: string[], b: string[]) => a.length === b.length && a.every((tag) => b.includes(tag));

const EditVideoModal: FC<EditVideoModalProps> = ({ video, onClose }) => {
  const { t } = useTranslation();
  const dispatch = useAppDispatch();
  const suggestions = useAppSelector((state) => state.search.suggestedTags ?? []);
  const tagsLabelId = useId();

  const [name, setName] = useState('');
  const [tags, setTags] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (video) {
      setName(videoDisplayName(video));
      setTags(video.tags ?? []);
      setError(null);
      setSaving(false);
    }
  }, [video]);

  if (!video) return null;

  const trimmed = name.trim();
  const nameChanged = trimmed !== videoDisplayName(video);
  const tagsChanged = !sameTags(tags, video.tags ?? []);
  const searchable = FEATURE_SEARCH === FEATURE_STATE.ON && !!video.searchEmbeddings;

  const save = async () => {
    if (!trimmed) return;
    const changes: { name?: string; tags?: string[] } = {};
    if (nameChanged) changes.name = trimmed;
    if (tagsChanged) changes.tags = tags;
    if (!nameChanged && !tagsChanged) {
      onClose();
      return;
    }
    setSaving(true);
    setError(null);
    const result = await dispatch(videoUpdate({ videoId: video.videoId, changes }));
    setSaving(false);
    if (videoUpdate.fulfilled.match(result)) {
      notify(t('libEditSaved'), NotificationSeverity.SUCCESS);
      onClose();
    } else {
      setError(result.payload?.message ?? t('libEditFailed'));
    }
  };

  return (
    <Modal
      open
      size='sm'
      className='vlib-dialog'
      modalHeading={t('libEditTitle')}
      primaryButtonText={t('libSave')}
      secondaryButtonText={t('cancel')}
      primaryButtonDisabled={!trimmed || saving || (!nameChanged && !tagsChanged)}
      loadingStatus={saving ? 'active' : 'inactive'}
      onRequestSubmit={() => void save()}
      onRequestClose={() => !saving && onClose()}
      data-testid='edit-video-modal'
    >
      <TextInput
        id='vlib-edit-name'
        labelText={t('libEditName')}
        value={name}
        invalid={!trimmed}
        invalidText={t('libEditNameRequired')}
        maxLength={255}
        onChange={(event) => setName(event.target.value)}
        data-modal-primary-focus
      />
      <div>
        <span id={tagsLabelId} className='vlib-label'>
          {t('libColTags')}
        </span>
        <TagInput labelledBy={tagsLabelId} value={tags} onChange={setTags} suggestions={suggestions} />
      </div>
      {searchable && tagsChanged && (
        <InlineNotification kind='info' lowContrast hideCloseButton title={t('libEditSearchNote')} />
      )}
      {error && <InlineNotification kind='error' lowContrast hideCloseButton title={error} />}
    </Modal>
  );
};

export default EditVideoModal;
