// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { ApiProperty, ApiPropertyOptional } from '@nestjs/swagger';
import { EVAMPipelines } from 'src/evam/models/evam.model';

/**
 * Deployment-wide defaults for new runs. Each run can still override them in
 * its own request; models are deliberately not part of this set.
 */
export interface SettingsValues {
  chunkDuration: number;
  samplingFrame: number;
  frameOverlap: number;
  evamPipeline: EVAMPipelines;
  produceFinalSummary: boolean;
  audioEnabled: boolean;
  audioUseFullTranscriptSummary: boolean;

  framePrompt: string;
  summaryMapPrompt: string;
  summaryReducePrompt: string;
  summarySinglePrompt: string;
  audioSummaryMapPrompt: string;
  audioSummaryReducePrompt: string;
  audioSummarySinglePrompt: string;

  searchMaxResults: number;
  searchMinPeakScore: number;
  searchAutoRefresh: boolean;
}

export type SettingsKey = keyof SettingsValues;
export type SettingsOverrides = Partial<SettingsValues>;

export interface SettingsLimits {
  /** Most frames the VLM accepts per chunk: frames per chunk + overlap. */
  multiFrame: number;
  chunkDurationMin: number;
  chunkDurationMax: number;
  samplingFrameMin: number;
  searchMaxResultsMax: number;
  promptMaxLength: number;
}

export interface SettingsRO {
  /** Effective defaults: factory values with the saved overrides applied. */
  values: SettingsValues;
  /** Values that apply when nothing is overridden (environment and templates). */
  factory: SettingsValues;
  overrides: SettingsOverrides;
  updatedAt: string | null;
  limits: SettingsLimits;
}

export interface SummaryPresetValues {
  chunkDuration: number;
  samplingFrame: number;
  frameOverlap: number;
  evamPipeline: EVAMPipelines;
}

export interface SummaryPreset extends SummaryPresetValues {
  id: string;
  name: string;
  builtIn: boolean;
  createdAt?: string;
}

export interface SummaryPresetDTO extends SummaryPresetValues {
  name: string;
}

export class SettingsROSwagger {
  @ApiProperty({ description: 'Effective defaults used for new runs' })
  values: SettingsValues;

  @ApiProperty({ description: 'Defaults supplied by the deployment' })
  factory: SettingsValues;

  @ApiProperty({ description: 'Values changed from the deployment defaults' })
  overrides: SettingsOverrides;

  @ApiPropertyOptional({ description: 'When the overrides were last saved' })
  updatedAt: string | null;

  @ApiProperty({ description: 'Bounds used to validate the values' })
  limits: SettingsLimits;
}

export class SummaryPresetDTOSwagger {
  @ApiProperty({ example: 'Night shift' })
  name: string;

  @ApiProperty({ example: 15, description: 'Chunk duration in seconds' })
  chunkDuration: number;

  @ApiProperty({ example: 6, description: 'Frames sampled per chunk' })
  samplingFrame: number;

  @ApiProperty({
    example: 0,
    description: 'Frames carried over from the previous chunk',
  })
  frameOverlap: number;

  @ApiProperty({
    enum: EVAMPipelines,
    example: EVAMPipelines.OBJECT_DETECTION,
  })
  evamPipeline: EVAMPipelines;
}
