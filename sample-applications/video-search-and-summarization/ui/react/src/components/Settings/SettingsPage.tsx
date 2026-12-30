// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Button, InlineLoading, InlineNotification, Modal, NumberInput, Tag, TextArea, TextInput } from '@carbon/react';
import { Launch, Reset, TrashCan } from '@carbon/icons-react';
import { FC, KeyboardEvent, ReactNode, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  APP_SUBTITLE,
  APP_URL,
  APP_VERSION,
  DOCS_BASE_URL,
  DOCS_VERSION,
  FEATURE_MUX,
  FEATURE_SEARCH,
  FEATURE_SUMMARY,
} from '../../config';
import { SettingsKey, SettingsValues, SummaryPresetValues } from '../../redux/settings/settings';
import {
  createPreset,
  deletePreset,
  loadModels,
  loadSettings,
  resetSettings,
  saveSettings,
  settingsSelector,
} from '../../redux/settings/settingsSlice';
import { useAppDispatch, useAppSelector } from '../../redux/store';
import { EvamPipelineOption } from '../../redux/summary/summary';
import { SettingsTab } from '../../redux/ui/ui.model';
import { UIActions, uiSelector } from '../../redux/ui/ui.slice';
import { videoApi } from '../../redux/video/videoApi';
import { FEATURE_STATE } from '../../utils/constant';
import { notify, NotificationSeverity } from '../Notification/notify';
import { SEARCH_OUTPUT_COUNT_MAX } from '../Search/searchFilterValues';
import { IntField, PipelineChoice, pipelineOptions, SwitchField } from './SettingsControls';
import { changedKeys, SettingsErrors, validateSampling, validateSettings } from './settingsForm';
import { availableSettingsTabs } from './settingsTabs';
import '../Videos/Videos.scss';
import './Settings.scss';

const MIN_PEAK_STEP = 0.05;

const features = {
  summary: FEATURE_SUMMARY === FEATURE_STATE.ON,
  search: FEATURE_SEARCH === FEATURE_STATE.ON,
};

const PROMPT_GROUPS: { title: string; keys: SettingsKey[] }[] = [
  {
    title: 'settingsPromptsVideo',
    keys: ['framePrompt', 'summaryMapPrompt', 'summaryReducePrompt', 'summarySinglePrompt'],
  },
  {
    title: 'settingsPromptsAudio',
    keys: ['audioSummaryMapPrompt', 'audioSummaryReducePrompt', 'audioSummarySinglePrompt'],
  },
];

const Card: FC<{ title: string; note?: ReactNode; className?: string; children: ReactNode }> = ({
  title,
  note,
  className,
  children,
}) => (
  <section className={`vset-card${className ? ` ${className}` : ''}`} aria-label={title}>
    <header className='vset-card__head'>
      <h3>{title}</h3>
      {note && <span className='vss-help'>{note}</span>}
    </header>
    <div className='vset-card__body'>{children}</div>
  </section>
);

const SettingsPage: FC = () => {
  const { t } = useTranslation();
  const dispatch = useAppDispatch();
  const { settingsTab } = useAppSelector(uiSelector);
  const { settings, models, status, error, saving } = useAppSelector(settingsSelector);

  const tabs = availableSettingsTabs(features);
  const activeTab = settingsTab && tabs.includes(settingsTab) ? settingsTab : tabs[0];

  const [draft, setDraft] = useState<SettingsValues | null>(settings?.values ?? null);
  const [confirmReset, setConfirmReset] = useState(false);
  const [pipelines, setPipelines] = useState<EvamPipelineOption[]>([]);

  useEffect(() => {
    document.getElementById('app-page-title')?.focus();
    if (status === 'idle' || status === 'error') void dispatch(loadSettings());
    void dispatch(loadModels());
    if (features.summary) {
      videoApi
        .systemConfig()
        .then((config) => setPipelines(config.meta?.evamPipelines ?? []))
        .catch(() => setPipelines([]));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // A fresh load or save replaces the draft with what the server now holds.
  const [draftSource, setDraftSource] = useState(settings);
  if (draftSource !== settings) {
    setDraftSource(settings);
    setDraft(settings?.values ?? null);
  }

  const errors: SettingsErrors = useMemo(
    () => (draft && settings ? validateSettings(draft, settings.limits, features) : {}),
    [draft, settings],
  );
  const dirty = useMemo(() => (draft && settings ? changedKeys(draft, settings.values) : []), [draft, settings]);
  const customised = useMemo(() => (draft && settings ? changedKeys(draft, settings.factory) : []), [draft, settings]);
  const hasErrors = Object.keys(errors).length > 0;

  const set = <K extends SettingsKey>(key: K, value: SettingsValues[K]) =>
    setDraft((current) => (current ? { ...current, [key]: value } : current));

  const err = (key: SettingsKey) => (errors[key] ? t(errors[key]!, { ...settings?.limits }) : undefined);

  const changedMark = (key: SettingsKey) =>
    settings && draft && customised.includes(key) ? (
      <button
        type='button'
        className='vset-reset-field'
        onClick={() => set(key, settings.factory[key])}
        title={t('settingsFieldReset')}
      >
        <Reset size={12} aria-hidden />
        {t('settingsFieldReset')}
      </button>
    ) : null;

  const labelWithReset = (key: SettingsKey, label: string) => (
    <span className='vset-label'>
      {label}
      {changedMark(key)}
    </span>
  );

  const save = async () => {
    if (!draft || hasErrors) return;
    const result = await dispatch(saveSettings(draft));
    if (saveSettings.fulfilled.match(result)) notify(t('settingsSaved'), NotificationSeverity.SUCCESS);
    else notify(result.payload ?? t('settingsSaveFailed'), NotificationSeverity.ERROR, 8000);
  };

  const reset = async () => {
    setConfirmReset(false);
    const result = await dispatch(resetSettings());
    if (resetSettings.fulfilled.match(result)) notify(t('settingsResetDone'), NotificationSeverity.SUCCESS);
    else notify(result.payload ?? t('settingsSaveFailed'), NotificationSeverity.ERROR, 8000);
  };

  const onTabKey = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
    event.preventDefault();
    const next = tabs[(index + (event.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length];
    dispatch(UIActions.openSettings(next));
    document.getElementById(`vset-tab-${next}`)?.focus();
  };

  const renderPipeline = (values: SettingsValues) => {
    const limits = settings!.limits;
    return (
      <div className='vset-grid'>
        {features.summary && (
          <Card title={t('settingsSummarization')}>
            <div className='vset-fields'>
              <IntField
                id='settings-chunk-duration'
                label={labelWithReset('chunkDuration', t('settingsChunkDuration'))}
                value={values.chunkDuration}
                min={limits.chunkDurationMin}
                max={limits.chunkDurationMax}
                helper={t('settingsChunkDurationHelp')}
                error={err('chunkDuration')}
                onChange={(value) => set('chunkDuration', value)}
              />
              <IntField
                id='settings-sampling-frame'
                label={labelWithReset('samplingFrame', t('FramePerChunkLabel'))}
                value={values.samplingFrame}
                min={limits.samplingFrameMin}
                max={limits.multiFrame}
                helper={t('settingsSamplingFrameHelp')}
                error={err('samplingFrame')}
                onChange={(value) => set('samplingFrame', value)}
              />
              <IntField
                id='settings-frame-overlap'
                label={labelWithReset('frameOverlap', t('settingsFrameOverlap'))}
                value={values.frameOverlap}
                min={0}
                max={limits.multiFrame}
                helper={t('settingsFrameOverlapHelp', { max: limits.multiFrame })}
                error={err('frameOverlap')}
                onChange={(value) => set('frameOverlap', value)}
              />
              <div className='vset-readonly'>
                <span className='cds--label'>{t('settingsMultiFrame')}</span>
                <b>{limits.multiFrame}</b>
                <span className='vss-help'>{t('settingsMultiFrameHelp')}</span>
              </div>
            </div>
            <PipelineChoice
              name='settings-evam-pipeline'
              legend={t('settingsPipeline')}
              options={pipelineOptions(pipelines)}
              value={values.evamPipeline}
              onChange={(value) => set('evamPipeline', value)}
            />
            <SwitchField
              id='settings-final-summary'
              label={t('settingsFinalSummary')}
              help={t('settingsFinalSummaryHelp')}
              checked={values.produceFinalSummary}
              onChange={(checked) => set('produceFinalSummary', checked)}
            />
          </Card>
        )}

        {features.summary && (
          <Card title={t('settingsAudio')}>
            <SwitchField
              id='settings-audio'
              label={t('settingsAudioEnabled')}
              help={t('settingsAudioEnabledHelp')}
              checked={values.audioEnabled}
              onChange={(checked) => set('audioEnabled', checked)}
            />
            <SwitchField
              id='settings-audio-full'
              label={t('settingsAudioFullTranscript')}
              help={t('settingsAudioFullTranscriptHelp')}
              checked={values.audioUseFullTranscriptSummary}
              onChange={(checked) => set('audioUseFullTranscriptSummary', checked)}
            />
          </Card>
        )}

        {features.search && (
          <Card title={t('search')}>
            <div className='vset-fields'>
              <IntField
                id='settings-search-max'
                label={labelWithReset('searchMaxResults', t('settingsSearchMax'))}
                value={values.searchMaxResults}
                min={1}
                max={Math.min(limits.searchMaxResultsMax, SEARCH_OUTPUT_COUNT_MAX)}
                helper={t('settingsSearchMaxHelp')}
                error={err('searchMaxResults')}
                onChange={(value) => set('searchMaxResults', value)}
              />
              <NumberInput
                id='settings-search-min-peak'
                label={labelWithReset('searchMinPeakScore', t('settingsMinPeak'))}
                value={Number.isFinite(values.searchMinPeakScore) ? values.searchMinPeakScore : ''}
                min={0}
                max={1}
                step={MIN_PEAK_STEP}
                allowEmpty
                helperText={t('settingsMinPeakHelp')}
                invalid={!!errors.searchMinPeakScore}
                invalidText={err('searchMinPeakScore')}
                onChange={(event, { value, direction }) => {
                  // Carbon's stepper jumps from 0 (or empty) straight to 1 instead of honouring `step`.
                  const current = values.searchMinPeakScore;
                  if (event?.type === 'click' && !(current > 0)) {
                    set('searchMinPeakScore', direction === 'up' ? MIN_PEAK_STEP : 0);
                    return;
                  }
                  set('searchMinPeakScore', value === '' || value === undefined ? NaN : Number(value));
                }}
              />
            </div>
            <SwitchField
              id='settings-auto-refresh'
              label={t('settingsAutoRefresh')}
              help={t('settingsAutoRefreshHelp')}
              checked={values.searchAutoRefresh}
              onChange={(checked) => set('searchAutoRefresh', checked)}
            />
          </Card>
        )}

        <Card title={t('settingsModels')} note={t('settingsModelsNote')} className='vset-card--wide'>
          {models === null ? (
            <InlineLoading description={t('settingsLoading')} />
          ) : models.length === 0 ? (
            <p className='vss-help'>{t('settingsModelsEmpty')}</p>
          ) : (
            <table className='vlib-table' data-testid='settings-models'>
              <thead>
                <tr>
                  <th>{t('settingsModelRole')}</th>
                  <th>{t('settingsModelName')}</th>
                  <th>{t('settingsModelDevice')}</th>
                </tr>
              </thead>
              <tbody>
                {models.map((model) => (
                  <tr key={model.role}>
                    <td>{t(`settingsRole_${model.role}`)}</td>
                    <td className='vset-mono'>{model.model ?? '–'}</td>
                    <td>{model.device ? <Tag size='sm'>{model.device}</Tag> : '–'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      </div>
    );
  };

  const renderPrompts = (values: SettingsValues) => (
    <div className='vset-stack'>
      {PROMPT_GROUPS.map((group) => (
        <Card key={group.title} title={t(group.title)}>
          {group.keys.map((key) => (
            <TextArea
              key={key}
              id={`settings-${key}`}
              labelText={labelWithReset(key, t(`settingsPrompt_${key}`))}
              helperText={t(`settingsPromptHelp_${key}`)}
              rows={key === 'framePrompt' ? 6 : 4}
              value={values[key] as string}
              maxCount={settings!.limits.promptMaxLength}
              invalid={!!errors[key]}
              invalidText={err(key)}
              onChange={(event) => set(key, event.target.value)}
            />
          ))}
        </Card>
      ))}
    </div>
  );

  const renderAbout = () => {
    const mode =
      FEATURE_MUX === 'SUMMARY_SEARCH'
        ? t('settingsModeUnified')
        : features.summary && features.search
          ? t('settingsModeBoth')
          : features.summary
            ? t('settingsModeSummary')
            : t('search');
    const links = [
      { label: t('railLearnGetStarted'), href: `${DOCS_BASE_URL}/get-started.html` },
      { label: t('settingsDocsRelease'), href: `${DOCS_BASE_URL}/release-notes.html` },
      { label: t('railLearnMcp'), href: `${DOCS_BASE_URL}/mcp-server.html` },
      { label: t('settingsApiDocs'), href: `${APP_URL}/docs` },
    ];
    return (
      <div className='vset-grid'>
        <Card title={t('settingsAbout')}>
          <dl className='vset-dl'>
            <dt>{t('settingsAppName')}</dt>
            <dd>
              {features.summary && features.search
                ? t('VSSBrand')
                : features.search
                  ? t('VSearchBrand')
                  : t('VSummBrand')}{' '}
              <span className='vss-help'>· {APP_SUBTITLE}</span>
            </dd>
            <dt>{t('settingsAppVersion')}</dt>
            <dd data-testid='settings-app-version'>{APP_VERSION}</dd>
            <dt>{t('settingsDocsVersion')}</dt>
            <dd>{DOCS_VERSION}</dd>
            <dt>{t('settingsMode')}</dt>
            <dd>{mode}</dd>
            <dt>{t('settingsLastSaved')}</dt>
            <dd>{settings?.updatedAt ? new Date(settings.updatedAt).toLocaleString() : t('settingsNeverSaved')}</dd>
          </dl>
        </Card>
        <Card title={t('settingsLinks')}>
          <ul className='vset-links'>
            {links.map((link) => (
              <li key={link.href}>
                <a href={link.href} target='_blank' rel='noopener noreferrer'>
                  {link.label}
                  <Launch size={14} aria-hidden />
                </a>
              </li>
            ))}
          </ul>
        </Card>
      </div>
    );
  };

  const editsDefaults = activeTab === SettingsTab.PIPELINE || activeTab === SettingsTab.PROMPTS;

  let body: ReactNode;
  if (!settings || !draft) {
    body =
      status === 'error' ? (
        <InlineNotification
          kind='error'
          lowContrast
          hideCloseButton
          title={t('settingsLoadFailed')}
          subtitle={error ?? undefined}
        />
      ) : (
        <InlineLoading description={t('settingsLoading')} />
      );
  } else if (activeTab === SettingsTab.PROMPTS) {
    body = renderPrompts(draft);
  } else if (activeTab === SettingsTab.PRESETS) {
    body = (
      <PresetsPanel
        draft={draft}
        pipelines={pipelineOptions(pipelines)}
        onUse={(values) => {
          setDraft({ ...draft, ...values });
          dispatch(UIActions.openSettings(SettingsTab.PIPELINE));
          notify(t('settingsPresetApplied'), NotificationSeverity.INFO);
        }}
      />
    );
  } else if (activeTab === SettingsTab.ABOUT) {
    body = renderAbout();
  } else {
    body = renderPipeline(draft);
  }

  return (
    <section className='vlib-page vset-page' data-testid='settings-page' aria-labelledby='app-page-title'>
      <div className='vlib-page__inner'>
        <div className='vlib-head'>
          <p>{t('settingsSubtitle')}</p>
        </div>

        <div className='vlib-tabs' role='tablist' aria-label={t('settingsTitle')}>
          {tabs.map((tab, index) => (
            <button
              key={tab}
              id={`vset-tab-${tab}`}
              type='button'
              role='tab'
              className='vlib-tab'
              aria-selected={activeTab === tab}
              aria-controls={`vset-panel-${tab}`}
              tabIndex={activeTab === tab ? 0 : -1}
              data-testid={`settings-tab-${tab}`}
              onClick={() => dispatch(UIActions.openSettings(tab))}
              onKeyDown={(event) => onTabKey(event, index)}
            >
              {t(`settingsTab_${tab}`)}
            </button>
          ))}
        </div>

        <div id={`vset-panel-${activeTab}`} role='tabpanel' aria-labelledby={`vset-tab-${activeTab}`}>
          {body}
        </div>

        {editsDefaults && settings && draft && (
          <div className='vset-footer' data-testid='settings-footer'>
            <span className='vss-help' aria-live='polite'>
              {hasErrors
                ? t('settingsHasErrors')
                : dirty.length > 0
                  ? t('settingsUnsaved', { count: dirty.length })
                  : customised.length > 0
                    ? t('settingsCustomised', { count: customised.length })
                    : t('settingsAllDefault')}
            </span>
            <div className='vset-footer__actions'>
              <Button
                kind='ghost'
                size='md'
                disabled={saving || Object.keys(settings.overrides).length === 0}
                onClick={() => setConfirmReset(true)}
              >
                {t('settingsResetAll')}
              </Button>
              <Button
                kind='secondary'
                size='md'
                disabled={saving || dirty.length === 0}
                onClick={() => setDraft(settings.values)}
              >
                {t('settingsDiscard')}
              </Button>
              <Button
                kind='primary'
                size='md'
                disabled={saving || dirty.length === 0 || hasErrors}
                onClick={() => void save()}
                data-testid='settings-save'
              >
                {saving ? t('settingsSaving') : t('settingsSave')}
              </Button>
            </div>
          </div>
        )}
      </div>

      {confirmReset && (
        <Modal
          open
          danger
          size='sm'
          className='vlib-dialog'
          modalHeading={t('settingsResetTitle')}
          primaryButtonText={t('settingsResetAll')}
          secondaryButtonText={t('cancel')}
          onRequestSubmit={() => void reset()}
          onRequestClose={() => setConfirmReset(false)}
        >
          <p>{t('settingsResetBody')}</p>
        </Modal>
      )}
    </section>
  );
};

/** Built-in and saved summary presets: list, delete custom, save new. */
const PresetsPanel: FC<{
  draft: SettingsValues;
  pipelines: EvamPipelineOption[];
  onUse: (values: SummaryPresetValues) => void;
}> = ({ draft, pipelines, onUse }) => {
  const { t } = useTranslation();
  const dispatch = useAppDispatch();
  const { presets, settings } = useAppSelector(settingsSelector);
  const blank = (): SummaryPresetValues & { name: string } => ({
    name: '',
    chunkDuration: draft.chunkDuration,
    samplingFrame: draft.samplingFrame,
    frameOverlap: draft.frameOverlap,
    evamPipeline: draft.evamPipeline,
  });
  const [form, setForm] = useState(blank);
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState<string | null>(null);

  const limits = settings!.limits;
  const errors = validateSampling(form, limits);
  const name = form.name.trim();
  const nameError = !name
    ? null
    : name.length > 60
      ? t('settingsPresetNameLong')
      : presets.some((preset) => preset.name.toLowerCase() === name.toLowerCase())
        ? t('settingsPresetNameTaken')
        : null;
  const canSave = !!name && !nameError && Object.keys(errors).length === 0 && !busy;
  const pipelineName = (value: string) => pipelines.find((option) => option.value === value)?.name ?? value;

  const save = async () => {
    if (!canSave) return;
    setBusy(true);
    const result = await dispatch(createPreset({ ...form, name }));
    setBusy(false);
    if (createPreset.fulfilled.match(result)) {
      notify(t('settingsPresetSaved', { name }), NotificationSeverity.SUCCESS);
      setForm(blank());
    } else notify(result.payload ?? t('settingsSaveFailed'), NotificationSeverity.ERROR, 8000);
  };

  const remove = async (id: string, presetName: string) => {
    setDeleting(id);
    const result = await dispatch(deletePreset(id));
    setDeleting(null);
    if (deletePreset.fulfilled.match(result)) {
      notify(t('settingsPresetDeleted', { name: presetName }), NotificationSeverity.SUCCESS);
    } else notify(result.payload ?? t('settingsSaveFailed'), NotificationSeverity.ERROR, 8000);
  };

  const err = (key: keyof SummaryPresetValues) => (errors[key] ? t(errors[key]!, { ...limits }) : undefined);

  return (
    <div className='vset-stack'>
      <Card title={t('settingsTab_presets')} note={t('settingsPresetsNote')}>
        <table className='vlib-table' data-testid='settings-presets'>
          <thead>
            <tr>
              <th>{t('settingsPresetName')}</th>
              <th>{t('settingsChunkDuration')}</th>
              <th>{t('FramePerChunkLabel')}</th>
              <th>{t('settingsFrameOverlap')}</th>
              <th>{t('settingsPipeline')}</th>
              <th>
                <span className='cds--visually-hidden'>{t('libColActions')}</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {presets.map((preset) => (
              <tr key={preset.id}>
                <td>
                  <b>{preset.name}</b>{' '}
                  {preset.builtIn && (
                    <Tag size='sm' type='cool-gray'>
                      {t('settingsBuiltIn')}
                    </Tag>
                  )}
                </td>
                <td>{t('settingsSeconds', { count: preset.chunkDuration })}</td>
                <td>{preset.samplingFrame}</td>
                <td>{preset.frameOverlap}</td>
                <td>{pipelineName(preset.evamPipeline)}</td>
                <td className='vset-row-actions'>
                  <Button kind='ghost' size='sm' onClick={() => onUse(preset)}>
                    {t('settingsPresetUse')}
                  </Button>
                  {!preset.builtIn && (
                    <Button
                      kind='danger--ghost'
                      size='sm'
                      hasIconOnly
                      renderIcon={TrashCan}
                      iconDescription={t('settingsPresetDelete', { name: preset.name })}
                      tooltipPosition='left'
                      disabled={deleting === preset.id}
                      onClick={() => void remove(preset.id, preset.name)}
                    />
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      <Card title={t('settingsPresetNew')} note={t('settingsPresetNewNote')}>
        <form
          className='vset-preset-form'
          onSubmit={(event) => {
            event.preventDefault();
            void save();
          }}
        >
          <TextInput
            id='settings-preset-name'
            labelText={t('settingsPresetName')}
            value={form.name}
            maxLength={60}
            invalid={!!nameError}
            invalidText={nameError ?? undefined}
            onChange={(event) => setForm({ ...form, name: event.target.value })}
          />
          <div className='vset-fields'>
            <IntField
              id='settings-preset-chunk'
              label={t('settingsChunkDuration')}
              value={form.chunkDuration}
              min={limits.chunkDurationMin}
              max={limits.chunkDurationMax}
              error={err('chunkDuration')}
              onChange={(value) => setForm({ ...form, chunkDuration: value })}
            />
            <IntField
              id='settings-preset-frames'
              label={t('FramePerChunkLabel')}
              value={form.samplingFrame}
              min={limits.samplingFrameMin}
              max={limits.multiFrame}
              error={err('samplingFrame')}
              onChange={(value) => setForm({ ...form, samplingFrame: value })}
            />
            <IntField
              id='settings-preset-overlap'
              label={t('settingsFrameOverlap')}
              value={form.frameOverlap}
              min={0}
              max={limits.multiFrame}
              error={err('frameOverlap')}
              onChange={(value) => setForm({ ...form, frameOverlap: value })}
            />
          </div>
          <PipelineChoice
            name='settings-preset-pipeline'
            legend={t('settingsPipeline')}
            options={pipelines}
            value={form.evamPipeline}
            onChange={(value) => setForm({ ...form, evamPipeline: value })}
          />
          <div>
            <Button type='submit' kind='primary' size='md' disabled={!canSave} data-testid='settings-preset-save'>
              {t('settingsPresetSave')}
            </Button>
          </div>
        </form>
      </Card>
    </div>
  );
};

export default SettingsPage;
