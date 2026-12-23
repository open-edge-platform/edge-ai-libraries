// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { NumberInput, Toggle } from '@carbon/react';
import { FC, ReactNode } from 'react';
import { EvamPipelineOption, EVAMPipelines } from '../../redux/summary/summary';

/** A labelled on/off switch with optional help, laid out as one row. */
export const SwitchField: FC<{
  id: string;
  label: string;
  help?: ReactNode;
  checked: boolean;
  disabled?: boolean;
  onChange: (checked: boolean) => void;
  testId?: string;
}> = ({ id, label, help, checked, disabled, onChange, testId }) => (
  <div className='vss-switch'>
    <Toggle
      id={id}
      size='sm'
      labelText={label}
      hideLabel
      labelA=''
      labelB=''
      aria-label={label}
      toggled={checked}
      disabled={disabled}
      onToggle={onChange}
      data-testid={testId}
    />
    <div className='vss-switch__text'>
      <label htmlFor={id}>{label}</label>
      {help && <span className='vss-help'>{help}</span>}
    </div>
  </div>
);

/** Whole-number input that keeps whatever was typed so an invalid entry is flagged, not reverted. */
export const IntField: FC<{
  id: string;
  label: ReactNode;
  value: number;
  min?: number;
  max?: number;
  step?: number;
  helper?: ReactNode;
  error?: string;
  disabled?: boolean;
  onChange: (value: number) => void;
}> = ({ id, label, value, min, max, step = 1, helper, error, disabled, onChange }) => (
  <NumberInput
    id={id}
    label={label}
    value={Number.isFinite(value) ? value : ''}
    min={min}
    max={max}
    step={step}
    allowEmpty
    disabled={disabled}
    helperText={helper}
    invalid={!!error}
    invalidText={error}
    onChange={(_event, { value: next }) => onChange(next === '' || next === undefined ? NaN : Number(next))}
  />
);

/** Ingestion pipeline choice as radio cards (name + description). */
export const PipelineChoice: FC<{
  name: string;
  legend: string;
  options: EvamPipelineOption[];
  value: EVAMPipelines | undefined;
  onChange: (value: EVAMPipelines) => void;
}> = ({ name, legend, options, value, onChange }) => (
  <fieldset className='vss-radio-cards'>
    <legend className='cds--label'>{legend}</legend>
    <div className='vss-radio-cards__grid'>
      {options.map((option) => (
        <label key={option.value} className={`vss-radio-card${value === option.value ? ' is-on' : ''}`}>
          <input
            type='radio'
            name={name}
            value={option.value}
            checked={value === option.value}
            onChange={() => onChange(option.value)}
          />
          <span>
            <b>{option.name}</b>
            {option.description && <small>{option.description}</small>}
          </span>
        </label>
      ))}
    </div>
  </fieldset>
);

/** Fallback names for the ingestion pipelines when the server metadata is not loaded. */
export const pipelineOptions = (fromServer: EvamPipelineOption[] | undefined): EvamPipelineOption[] =>
  fromServer && fromServer.length > 0
    ? fromServer
    : [
        { name: 'Ingestion with Object Detection', description: '', value: EVAMPipelines.OBJECT_DETECTION },
        { name: 'Simple ingestion', description: '', value: EVAMPipelines.BASIC_INGESTION },
      ];
