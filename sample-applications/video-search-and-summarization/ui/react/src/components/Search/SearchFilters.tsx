// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Calendar, ChevronDown, ListNumbered, Tag as TagIcon, Target, type CarbonIconType } from '@carbon/icons-react';
import { FC, KeyboardEvent, ReactNode, useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { TimeFilterSelection, TimeFilterUnit } from '../../redux/search/search';
import { formatMinPeakScore, minPeakScoreOnValue, parseScoreText, SEARCH_OUTPUT_COUNT_MAX } from './searchFilterValues';
import './SearchEntry.scss';

/** The filters a search runs with. `timeFilter: null` searches every video. */
export interface SearchFilterValues {
  timeFilter: TimeFilterSelection | null;
  topK: number;
  /** 0 = off. */
  minPeakScore: number;
  /** Empty = videos with any tag. */
  tags: string[];
}

export type SearchFilterKey = 'date' | 'count' | 'score' | 'tags';

const UNITS: TimeFilterUnit[] = ['minutes', 'hours', 'days', 'weeks'];
const UNIT_LABEL: Record<TimeFilterUnit, string> = {
  minutes: 'timeFilterMinutes',
  hours: 'timeFilterHours',
  days: 'timeFilterDays',
  weeks: 'timeFilterWeeks',
};
const DATE_PRESETS: { value: number; unit: TimeFilterUnit; label: string }[] = [
  { value: 1, unit: 'hours', label: '1 h' },
  { value: 24, unit: 'hours', label: '24 h' },
  { value: 7, unit: 'days', label: '7 d' },
  { value: 30, unit: 'days', label: '30 d' },
];
const DATE_ON_DEFAULT = { value: 2, unit: 'days' as TimeFilterUnit };
const SCORE_MIN = 0.05;
const SCORE_STEP = 0.05;
// Quick tag clicks are batched into one re-run.
const TAG_COMMIT_DELAY_MS = 600;

const isRelative = (timeFilter: TimeFilterSelection | null | undefined): boolean =>
  !!timeFilter && !!timeFilter.value && timeFilter.value > 0 && !!timeFilter.unit;

/** A date filter that limits the search (relative window or absolute range). */
export const isTimeFilterSet = (timeFilter: TimeFilterSelection | null | undefined): boolean =>
  isRelative(timeFilter) || !!timeFilter?.start || !!timeFilter?.end;

const sameTags = (a: string[], b: string[]) => a.length === b.length && a.every((tag) => b.includes(tag));

/** Which filters differ from the defaults. Sorting and grouping are not filters. */
export const changedFilters = (values: SearchFilterValues, defaults: SearchFilterValues): Set<SearchFilterKey> => {
  const changed = new Set<SearchFilterKey>();
  if (isTimeFilterSet(values.timeFilter) !== isTimeFilterSet(defaults.timeFilter)) changed.add('date');
  else if (
    isTimeFilterSet(values.timeFilter) &&
    (values.timeFilter?.value !== defaults.timeFilter?.value || values.timeFilter?.unit !== defaults.timeFilter?.unit)
  )
    changed.add('date');
  if (values.topK !== defaults.topK) changed.add('count');
  if (Math.abs(values.minPeakScore - defaults.minPeakScore) > 1e-9) changed.add('score');
  if (!sameTags(values.tags, defaults.tags)) changed.add('tags');
  return changed;
};

/* ------------------------------------------------------------------ */
/* Chip + popover                                                      */
/* ------------------------------------------------------------------ */

interface FilterChipProps {
  id: string;
  icon?: CarbonIconType;
  label: string;
  value: string;
  /** Highlighted: differs from the default. */
  set?: boolean;
  open: boolean;
  onToggle: () => void;
  onClose: () => void;
  /** Open the popover leftwards from the chip's right edge. */
  alignEnd?: boolean;
  popoverLabel: string;
  popoverClassName?: string;
  children: ReactNode;
}

/** A chip that shows a setting's current value and opens a small panel to change it. */
export const FilterChip: FC<FilterChipProps> = ({
  id,
  icon: Icon,
  label,
  value,
  set = false,
  open,
  onToggle,
  onClose,
  alignEnd = false,
  popoverLabel,
  popoverClassName,
  children,
}) => {
  const wrapRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const popoverId = `${id}-popover`;

  useEffect(() => {
    if (!open) return;
    const onMouseDown = (event: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(event.target as Node)) onClose();
    };
    document.addEventListener('mousedown', onMouseDown);
    return () => document.removeEventListener('mousedown', onMouseDown);
  }, [open, onClose]);

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'Escape' || !open) return;
    event.stopPropagation();
    onClose();
    buttonRef.current?.focus();
  };

  return (
    <div className={`vss-fchip${alignEnd ? ' vss-fchip--end' : ''}`} ref={wrapRef} onKeyDown={onKeyDown}>
      <button
        ref={buttonRef}
        type='button'
        id={id}
        className={`vss-fchip__btn${set ? ' is-set' : ''}${open ? ' is-open' : ''}`}
        aria-expanded={open}
        aria-controls={open ? popoverId : undefined}
        aria-haspopup='dialog'
        onClick={onToggle}
      >
        {Icon && <Icon size={14} aria-hidden='true' className='vss-fchip__icon' />}
        <span className='vss-fchip__label'>{label}</span>
        <b className='vss-fchip__value'>{value}</b>
        <ChevronDown size={14} aria-hidden='true' className='vss-fchip__chev' />
      </button>
      {open && (
        <div
          id={popoverId}
          className={`vss-fpop${popoverClassName ? ` ${popoverClassName}` : ''}`}
          role='dialog'
          aria-label={popoverLabel}
        >
          {children}
        </div>
      )}
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Panels                                                              */
/* ------------------------------------------------------------------ */

const DatePanel: FC<{
  value: TimeFilterSelection | null;
  onChange: (timeFilter: TimeFilterSelection | null) => void;
  idPrefix: string;
}> = ({ value, onChange, idPrefix }) => {
  const { t } = useTranslation();
  const on = isTimeFilterSet(value);
  const relative = isRelative(value);
  const current = relative ? { value: value!.value!, unit: value!.unit! } : DATE_ON_DEFAULT;
  const [draft, setDraft] = useState(String(current.value));
  const [error, setError] = useState(false);

  const apply = (next: { value: number; unit: TimeFilterUnit }) => {
    setDraft(String(next.value));
    setError(false);
    onChange(next);
  };

  const commitDraft = () => {
    const parsed = Number(draft);
    if (!/^\d+$/.test(draft.trim()) || parsed < 1) {
      setError(true);
      return;
    }
    if (parsed !== current.value || !relative) apply({ value: parsed, unit: current.unit });
    else setError(false);
  };

  const help = !on
    ? t('timeFilterSummaryAll')
    : relative
      ? t('timeFilterSummary', {
          value: current.value,
          unit: t(`searchUnit_${current.unit}`, { count: current.value }),
        })
      : t('searchFilterDateCustomHelp');

  return (
    <>
      <h6>{t('timeFilterGroupLabel')}</h6>
      <label className='vss-fpop__opt'>
        <input
          type='radio'
          name={`${idPrefix}-date`}
          checked={!on}
          onChange={() => {
            setError(false);
            onChange(null);
          }}
        />
        {t('searchFilterAnyTime')}
      </label>
      <label className='vss-fpop__opt'>
        <input type='radio' name={`${idPrefix}-date`} checked={on} onChange={() => apply(current)} />
        {t('searchFilterInTheLast')}
      </label>
      <div className={`vss-fpop__row${relative ? '' : ' is-dim'}`}>
        <input
          type='text'
          inputMode='numeric'
          className={`vss-fpop__num${error ? ' is-invalid' : ''}`}
          aria-label={t('timeFilterValueLabel')}
          aria-invalid={error}
          aria-describedby={error ? `${idPrefix}-date-error` : undefined}
          value={draft}
          disabled={!relative}
          onChange={(event) => {
            setDraft(event.target.value);
            setError(false);
          }}
          onBlur={commitDraft}
          onKeyDown={(event) => {
            if (event.key === 'Enter') commitDraft();
          }}
        />
        <select
          className='vss-fpop__select'
          aria-label={t('timeFilterUnit')}
          value={current.unit}
          disabled={!relative}
          onChange={(event) => apply({ value: current.value, unit: event.target.value as TimeFilterUnit })}
        >
          {UNITS.map((unit) => (
            <option key={unit} value={unit}>
              {t(UNIT_LABEL[unit])}
            </option>
          ))}
        </select>
      </div>
      {error && (
        <p className='vss-fpop__error' id={`${idPrefix}-date-error`} role='alert'>
          {t('timeFilterInvalid')}
        </p>
      )}
      <div className='vss-fpop__presets'>
        {DATE_PRESETS.map((preset) => (
          <button
            key={preset.label}
            type='button'
            className={`vss-pill vss-pill--sm${relative && current.value === preset.value && current.unit === preset.unit ? ' is-on' : ''}`}
            onClick={() => apply({ value: preset.value, unit: preset.unit })}
          >
            {preset.label}
          </button>
        ))}
      </div>
      <p className='vss-fpop__help'>{help}</p>
    </>
  );
};

/** Range input that reports only on release (pointer up, key up, blur), not while dragging. */
const CommitRange: FC<{
  value: number;
  min: number;
  max: number;
  step: number;
  label: string;
  disabled?: boolean;
  format: (value: number) => string;
  onCommit: (value: number) => void;
  /** Makes the value typeable; returns null when the text is not a valid value. */
  parse?: (text: string) => number | null;
  inputLabel?: string;
  invalidText?: string;
}> = ({ value, min, max, step, label, disabled, format, onCommit, parse, inputLabel, invalidText }) => {
  const [draft, setDraft] = useState<number | null>(null);
  const [text, setText] = useState<string | null>(null);
  const shown = draft ?? value;
  const invalid = text !== null && parse?.(text) === null;
  const commit = () => {
    if (draft !== null && draft !== value) onCommit(draft);
    setDraft(null);
  };
  const commitText = () => {
    if (text === null || !parse) return;
    const typed = parse(text);
    if (typed === null) return;
    if (typed !== value) onCommit(typed);
    setText(null);
  };
  const errorId = useId();
  return (
    <>
      <div className={`vss-fpop__row${disabled ? ' is-dim' : ''}`}>
        <input
          type='range'
          min={min}
          max={max}
          step={step}
          value={shown}
          aria-label={label}
          disabled={disabled}
          onChange={(event) => {
            setText(null);
            setDraft(Number(event.target.value));
          }}
          onPointerUp={commit}
          onKeyUp={commit}
          onBlur={commit}
        />
        {parse && !disabled ? (
          <input
            type='text'
            inputMode='decimal'
            className={`vss-fpop__num${invalid ? ' is-invalid' : ''}`}
            aria-label={inputLabel ?? label}
            aria-invalid={invalid}
            aria-describedby={invalid ? errorId : undefined}
            value={text ?? format(shown)}
            onChange={(event) => setText(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                event.preventDefault();
                commitText();
              }
            }}
            onBlur={commitText}
          />
        ) : (
          <output>{disabled ? '–' : format(shown)}</output>
        )}
      </div>
      {invalid && invalidText && (
        <p id={errorId} className='vss-fpop__error' role='alert'>
          {invalidText}
        </p>
      )}
    </>
  );
};

const CountPanel: FC<{ value: number; onChange: (topK: number) => void }> = ({ value, onChange }) => {
  const { t } = useTranslation();
  return (
    <>
      <h6>{t('searchFilterResultsTitle')}</h6>
      <CommitRange
        value={value}
        min={1}
        max={SEARCH_OUTPUT_COUNT_MAX}
        step={1}
        label={t('searchFilterResultsTitle')}
        format={String}
        onCommit={onChange}
      />
      <p className='vss-fpop__help'>{t('searchFilterResultsHelp', { count: value })}</p>
    </>
  );
};

const ScorePanel: FC<{ value: number; defaultValue: number; onChange: (score: number) => void; idPrefix: string }> = ({
  value,
  defaultValue,
  onChange,
  idPrefix,
}) => {
  const { t } = useTranslation();
  const on = value > 0;
  const toggleId = `${idPrefix}-score-on`;
  return (
    <>
      <h6>{t('searchFilterScoreTitle')}</h6>
      <label className='vss-fpop__toggle' htmlFor={toggleId}>
        <input
          id={toggleId}
          type='checkbox'
          role='switch'
          checked={on}
          onChange={(event) => onChange(event.target.checked ? minPeakScoreOnValue(defaultValue) : 0)}
        />
        <i aria-hidden='true' />
        {t('searchFilterHideWeak')}
      </label>
      <CommitRange
        value={on ? value : minPeakScoreOnValue(defaultValue)}
        min={SCORE_MIN}
        max={1}
        step={SCORE_STEP}
        label={t('minPeakScoreSliderLabel')}
        disabled={!on}
        format={formatMinPeakScore}
        parse={parseScoreText}
        inputLabel={t('minPeakScoreInputLabel')}
        invalidText={t('searchFilterScoreInvalid')}
        onCommit={(score) => onChange(Math.round(score * 1000) / 1000)}
      />
      <p className='vss-fpop__help'>
        {on ? t('searchFilterScoreHelp', { value: formatMinPeakScore(value) }) : t('searchFilterScoreHelpOff')}
      </p>
    </>
  );
};

const TagsPanel: FC<{ value: string[]; options: string[]; onChange: (tags: string[]) => void }> = ({
  value,
  options,
  onChange,
}) => {
  const { t } = useTranslation();
  const [query, setQuery] = useState('');
  const [draft, setDraft] = useState<string[] | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pending = useRef<string[] | null>(null);
  const onChangeRef = useRef(onChange);
  useEffect(() => {
    onChangeRef.current = onChange;
  }, [onChange]);

  // Closing the panel applies a batch that is still waiting.
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
      if (pending.current) onChangeRef.current(pending.current);
    },
    [],
  );

  const selected = draft ?? value;
  // Tags saved on a query stay listed even if no video carries them any more.
  const all = [...new Set([...options, ...value])].sort((a, b) => a.localeCompare(b));
  const needle = query.trim().toLowerCase();
  const list = needle ? all.filter((tag) => tag.toLowerCase().includes(needle)) : all;

  const toggle = (tag: string, checked: boolean) => {
    const next = checked ? [...selected, tag] : selected.filter((item) => item !== tag);
    setDraft(next);
    pending.current = next;
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      timer.current = null;
      const batch = pending.current;
      pending.current = null;
      setDraft(null);
      if (batch) onChangeRef.current(batch);
    }, TAG_COMMIT_DELAY_MS);
  };

  return (
    <>
      <h6>{t('libColTags')}</h6>
      {all.length > 0 ? (
        <>
          <input
            type='search'
            className='vss-fpop__text'
            placeholder={t('searchFilterTagsFind')}
            aria-label={t('searchFilterTagsFind')}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
          <div className='vss-fpop__list' role='group' aria-label={t('libColTags')}>
            {list.map((tag) => (
              <label key={tag} className='vss-fpop__opt'>
                <input
                  type='checkbox'
                  checked={selected.includes(tag)}
                  onChange={(event) => toggle(tag, event.target.checked)}
                />
                <span>{tag}</span>
              </label>
            ))}
            {list.length === 0 && (
              <p className='vss-fpop__help'>{t('searchFilterTagsNoMatch', { query: query.trim() })}</p>
            )}
          </div>
        </>
      ) : (
        <p className='vss-fpop__help'>{t('searchFilterTagsEmpty')}</p>
      )}
      <p className='vss-fpop__help'>
        {selected.length > 0 ? t('searchFilterTagsHelp', { tags: selected.join(', ') }) : t('searchFilterTagsHelpAny')}
      </p>
    </>
  );
};

/* ------------------------------------------------------------------ */
/* Row                                                                 */
/* ------------------------------------------------------------------ */

export interface SearchFiltersProps {
  values: SearchFilterValues;
  defaults: SearchFilterValues;
  /** Tags the user can pick from (all tags known to the library). */
  tagOptions: string[];
  onChange: (patch: Partial<SearchFilterValues>) => void;
  /** Shown as a "Reset filters" link when set and a filter differs from the defaults. */
  onReset?: () => void;
  center?: boolean;
  ariaLabel: string;
}

export const SearchFilters: FC<SearchFiltersProps> = ({
  values,
  defaults,
  tagOptions,
  onChange,
  onReset,
  center = false,
  ariaLabel,
}) => {
  const { t } = useTranslation();
  const idPrefix = useId().replace(/:/g, '');
  const [open, setOpen] = useState<SearchFilterKey | null>(null);
  const changed = changedFilters(values, defaults);
  const close = () => setOpen(null);
  const chip = (key: SearchFilterKey) => ({
    id: `${idPrefix}-${key}`,
    open: open === key,
    onToggle: () => setOpen((current) => (current === key ? null : key)),
    onClose: close,
    set: changed.has(key),
  });

  const timeFilter = values.timeFilter;
  const dateValue = isRelative(timeFilter)
    ? t('searchFilterLast', {
        value: timeFilter!.value,
        unit: t(`searchUnit_${timeFilter!.unit!}`, { count: timeFilter!.value }),
      })
    : isTimeFilterSet(timeFilter)
      ? t('searchFilterDateCustom')
      : t('searchFilterAnyTime');
  const scoreValue = values.minPeakScore > 0 ? formatMinPeakScore(values.minPeakScore) : t('stateOff');
  const tagsValue =
    values.tags.length === 0
      ? t('searchFilterTagsAny')
      : values.tags.length <= 2
        ? values.tags.join(', ')
        : t('searchFilterTagsCount', { count: values.tags.length });

  return (
    <div className={`vss-filters${center ? ' vss-filters--center' : ''}`} role='group' aria-label={ariaLabel}>
      <FilterChip
        {...chip('date')}
        icon={Calendar}
        label={t('timeFilterGroupLabel')}
        value={dateValue}
        popoverLabel={t('timeFilterGroupLabel')}
      >
        <DatePanel value={timeFilter} onChange={(next) => onChange({ timeFilter: next })} idPrefix={idPrefix} />
      </FilterChip>
      <FilterChip
        {...chip('count')}
        icon={ListNumbered}
        label={t('searchFilterResults')}
        value={String(values.topK)}
        popoverLabel={t('searchFilterResultsTitle')}
      >
        <CountPanel value={values.topK} onChange={(topK) => onChange({ topK })} />
      </FilterChip>
      <FilterChip
        {...chip('score')}
        icon={Target}
        label={t('searchFilterScore')}
        value={scoreValue}
        popoverLabel={t('searchFilterScoreTitle')}
      >
        <ScorePanel
          value={values.minPeakScore}
          defaultValue={defaults.minPeakScore}
          onChange={(minPeakScore) => onChange({ minPeakScore })}
          idPrefix={idPrefix}
        />
      </FilterChip>
      <FilterChip
        {...chip('tags')}
        icon={TagIcon}
        label={t('libColTags')}
        value={tagsValue}
        popoverLabel={t('libColTags')}
        alignEnd
      >
        <TagsPanel value={values.tags} options={tagOptions} onChange={(tags) => onChange({ tags })} />
      </FilterChip>
      {onReset && changed.size > 0 && (
        <button
          type='button'
          className='vss-link'
          onClick={() => {
            close();
            onReset();
          }}
        >
          {t('searchFilterReset')}
        </button>
      )}
    </div>
  );
};

export default SearchFilters;
