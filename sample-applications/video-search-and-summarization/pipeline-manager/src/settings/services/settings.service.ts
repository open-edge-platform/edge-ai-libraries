// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import {
  BadRequestException,
  Injectable,
  Logger,
  NotFoundException,
  OnModuleInit,
} from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { randomUUID } from 'crypto';
import { EVAMPipelines } from 'src/evam/models/evam.model';
import {
  SettingsKey,
  SettingsLimits,
  SettingsOverrides,
  SettingsRO,
  SettingsValues,
  SummaryPreset,
  SummaryPresetValues,
} from '../models/settings.model';
import { SettingsDbService } from './settings-db.service';

/** Supplies part of the factory defaults; registered by the service that owns them. */
export type SettingsFactoryProvider = () => Partial<SettingsValues>;

const PROMPT_KEYS = [
  'framePrompt',
  'summaryMapPrompt',
  'summaryReducePrompt',
  'summarySinglePrompt',
  'audioSummaryMapPrompt',
  'audioSummaryReducePrompt',
  'audioSummarySinglePrompt',
] as const;

const BOOLEAN_KEYS = [
  'produceFinalSummary',
  'audioEnabled',
  'audioUseFullTranscriptSummary',
  'searchAutoRefresh',
] as const;

const INTEGER_KEYS = [
  'chunkDuration',
  'samplingFrame',
  'frameOverlap',
  'searchMaxResults',
] as const;

const SETTINGS_KEYS: SettingsKey[] = [
  ...INTEGER_KEYS,
  ...BOOLEAN_KEYS,
  ...PROMPT_KEYS,
  'evamPipeline',
  'searchMinPeakScore',
];

const isPlainObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

/**
 * Deployment-wide defaults for new summary and search runs.
 *
 * Factory values come from the environment and prompt templates (registered by
 * the services that own them); operators can override them from the UI. Only
 * the overrides are stored, so a changed environment value still applies to
 * every setting nobody has changed.
 */
@Injectable()
export class SettingsService implements OnModuleInit {
  static readonly DEFAULTS_KEY = 'defaults';
  static readonly MAX_CUSTOM_PRESETS = 50;
  static readonly PRESET_NAME_MAX = 60;

  // Chunking matches the Balanced built-in preset.
  static readonly BASE_DEFAULTS: SettingsValues = {
    chunkDuration: 18,
    samplingFrame: 6,
    frameOverlap: 0,
    evamPipeline: EVAMPipelines.OBJECT_DETECTION,
    produceFinalSummary: true,
    audioEnabled: true,
    audioUseFullTranscriptSummary: false,
    framePrompt: '',
    summaryMapPrompt: '',
    summaryReducePrompt: '',
    summarySinglePrompt: '',
    audioSummaryMapPrompt: '',
    audioSummaryReducePrompt: '',
    audioSummarySinglePrompt: '',
    searchMaxResults: 10,
    searchMinPeakScore: 0,
    searchAutoRefresh: true,
  };

  static readonly BUILT_IN_PRESETS: SummaryPreset[] = [
    {
      id: 'builtin-faster',
      name: 'Faster',
      builtIn: true,
      chunkDuration: 30,
      samplingFrame: 5,
      frameOverlap: 0,
      evamPipeline: EVAMPipelines.BASIC_INGESTION,
    },
    {
      id: 'builtin-balanced',
      name: 'Balanced',
      builtIn: true,
      chunkDuration: 18,
      samplingFrame: 6,
      frameOverlap: 0,
      evamPipeline: EVAMPipelines.OBJECT_DETECTION,
    },
    {
      id: 'builtin-detail',
      name: 'Detailed',
      builtIn: true,
      chunkDuration: 6,
      samplingFrame: 6,
      frameOverlap: 0,
      evamPipeline: EVAMPipelines.OBJECT_DETECTION,
    },
  ];

  private readonly logger = new Logger(SettingsService.name);
  private readonly factories: SettingsFactoryProvider[] = [];
  private overrides: SettingsOverrides = {};
  private updatedAt: string | null = null;

  constructor(
    private $db: SettingsDbService,
    private $config: ConfigService,
  ) {}

  async onModuleInit(): Promise<void> {
    try {
      const saved = await this.$db.readSetting(SettingsService.DEFAULTS_KEY);
      if (saved) {
        this.overrides = this.sanitizeStored(saved.value);
        this.updatedAt = saved.updatedAt
          ? new Date(saved.updatedAt).toISOString()
          : null;
      }
    } catch (error) {
      this.logger.warn(
        `Could not load saved settings; using deployment defaults: ${(error as Error).message}`,
      );
    }
  }

  registerFactory(provider: SettingsFactoryProvider): void {
    this.factories.push(provider);
  }

  getOverrides(): SettingsOverrides {
    return { ...this.overrides };
  }

  getOverride<K extends SettingsKey>(key: K): SettingsValues[K] | undefined {
    return this.overrides[key] as SettingsValues[K] | undefined;
  }

  factory(): SettingsValues {
    const values: SettingsValues = { ...SettingsService.BASE_DEFAULTS };
    for (const provider of this.factories) {
      Object.assign(values, provider());
    }
    return values;
  }

  limits(): SettingsLimits {
    const configured = Number(
      this.$config.get<number | string>('openai.vlmCaptioning.multiFrame'),
    );
    return {
      multiFrame:
        Number.isInteger(configured) && configured > 0 ? configured : 12,
      chunkDurationMin: 2,
      chunkDurationMax: 600,
      samplingFrameMin: 2,
      searchMaxResultsMax: 20,
      promptMaxLength: 20000,
    };
  }

  view(): SettingsRO {
    const factory = this.factory();
    return {
      values: { ...factory, ...this.overrides },
      factory,
      overrides: this.getOverrides(),
      updatedAt: this.updatedAt,
      limits: this.limits(),
    };
  }

  /** Replaces the overrides. Values equal to the factory default are not stored. */
  async update(input: unknown): Promise<SettingsRO> {
    const factory = this.factory();
    const values = this.validate(input, factory);

    const next: SettingsOverrides = {};
    for (const key of Object.keys(values) as SettingsKey[]) {
      if (values[key] !== factory[key]) {
        (next as Record<string, unknown>)[key] = values[key];
      }
    }

    const saved = await this.$db.writeSetting(
      SettingsService.DEFAULTS_KEY,
      next as Record<string, unknown>,
    );
    this.overrides = next;
    this.updatedAt = saved.updatedAt
      ? new Date(saved.updatedAt).toISOString()
      : new Date().toISOString();
    return this.view();
  }

  async reset(): Promise<SettingsRO> {
    return await this.update({});
  }

  async listPresets(): Promise<SummaryPreset[]> {
    const custom = await this.$db.readPresets();
    return [
      ...SettingsService.BUILT_IN_PRESETS.map((preset) =>
        this.fitPreset(preset),
      ),
      ...custom.map((entity) => ({
        ...entity.values,
        id: entity.id,
        name: entity.name,
        builtIn: false,
        createdAt: entity.createdAt
          ? new Date(entity.createdAt).toISOString()
          : undefined,
      })),
    ];
  }

  async createPreset(input: unknown): Promise<SummaryPreset> {
    if (!isPlainObject(input)) {
      throw new BadRequestException('Preset must be an object.');
    }
    const name = typeof input.name === 'string' ? input.name.trim() : '';
    if (!name || name.length > SettingsService.PRESET_NAME_MAX) {
      throw new BadRequestException(
        `Preset name must be 1-${SettingsService.PRESET_NAME_MAX} characters.`,
      );
    }

    const { name: _name, ...rest } = input;
    const sampling = this.validate(rest, this.factory(), true);
    const values: SummaryPresetValues = {
      chunkDuration: sampling.chunkDuration!,
      samplingFrame: sampling.samplingFrame!,
      frameOverlap: sampling.frameOverlap!,
      evamPipeline: sampling.evamPipeline!,
    };

    const existing = await this.listPresets();
    if (
      existing.some(
        (preset) => preset.name.toLowerCase() === name.toLowerCase(),
      )
    ) {
      throw new BadRequestException(`A preset named "${name}" already exists.`);
    }
    if (
      existing.filter((preset) => !preset.builtIn).length >=
      SettingsService.MAX_CUSTOM_PRESETS
    ) {
      throw new BadRequestException(
        `At most ${SettingsService.MAX_CUSTOM_PRESETS} presets can be saved.`,
      );
    }

    const entity = await this.$db.createPreset(randomUUID(), name, values);
    return {
      ...values,
      id: entity.id,
      name: entity.name,
      builtIn: false,
      createdAt: entity.createdAt
        ? new Date(entity.createdAt).toISOString()
        : undefined,
    };
  }

  async removePreset(id: string): Promise<void> {
    if (SettingsService.BUILT_IN_PRESETS.some((preset) => preset.id === id)) {
      throw new BadRequestException('Built-in presets cannot be deleted.');
    }
    if (!(await this.$db.removePreset(id))) {
      throw new NotFoundException('Preset not found.');
    }
  }

  /** Built-in presets must still fit the VLM's frame limit on this deployment. */
  private fitPreset(preset: SummaryPreset): SummaryPreset {
    const { multiFrame, samplingFrameMin } = this.limits();
    const samplingFrame = Math.max(
      samplingFrameMin,
      Math.min(preset.samplingFrame, multiFrame - preset.frameOverlap),
    );
    return { ...preset, samplingFrame };
  }

  /**
   * Validates a settings payload. Throws on unknown keys, wrong types and
   * out-of-range values. With `presetOnly`, only the sampling/ingestion keys are
   * accepted and all of them are required.
   */
  private validate(
    input: unknown,
    factory: SettingsValues,
    presetOnly = false,
  ): SettingsOverrides {
    if (!isPlainObject(input)) {
      throw new BadRequestException('Settings must be an object.');
    }

    const limits = this.limits();
    const allowed: SettingsKey[] = presetOnly
      ? ['chunkDuration', 'samplingFrame', 'frameOverlap', 'evamPipeline']
      : SETTINGS_KEYS;
    const unknown = Object.keys(input).filter(
      (key) => !allowed.includes(key as SettingsKey),
    );
    if (unknown.length > 0) {
      throw new BadRequestException(`Unknown settings: ${unknown.join(', ')}.`);
    }
    if (presetOnly) {
      const missing = allowed.filter((key) => input[key] === undefined);
      if (missing.length > 0) {
        throw new BadRequestException(
          `Missing settings: ${missing.join(', ')}.`,
        );
      }
    }

    const out: Record<string, unknown> = {};
    const integer = (key: string, min: number, max: number) => {
      const value = input[key];
      if (value === undefined) return;
      if (
        typeof value !== 'number' ||
        !Number.isInteger(value) ||
        value < min ||
        value > max
      ) {
        throw new BadRequestException(
          `${key} must be a whole number from ${min} to ${max}.`,
        );
      }
      out[key] = value;
    };

    integer('chunkDuration', limits.chunkDurationMin, limits.chunkDurationMax);
    integer('samplingFrame', limits.samplingFrameMin, limits.multiFrame);
    integer('frameOverlap', 0, limits.multiFrame - 1);
    integer('searchMaxResults', 1, limits.searchMaxResultsMax);

    for (const key of BOOLEAN_KEYS) {
      if (input[key] === undefined) continue;
      if (typeof input[key] !== 'boolean') {
        throw new BadRequestException(`${key} must be true or false.`);
      }
      out[key] = input[key];
    }

    for (const key of PROMPT_KEYS) {
      const value = input[key];
      if (value === undefined) continue;
      if (
        typeof value !== 'string' ||
        !value.trim() ||
        value.length > limits.promptMaxLength
      ) {
        throw new BadRequestException(
          `${key} must be non-empty text of at most ${limits.promptMaxLength} characters.`,
        );
      }
      out[key] = value;
    }

    if (input.evamPipeline !== undefined) {
      if (
        !Object.values(EVAMPipelines).includes(
          input.evamPipeline as EVAMPipelines,
        )
      ) {
        throw new BadRequestException(
          `evamPipeline must be one of: ${Object.values(EVAMPipelines).join(', ')}.`,
        );
      }
      out.evamPipeline = input.evamPipeline;
    }

    if (input.searchMinPeakScore !== undefined) {
      const value = input.searchMinPeakScore;
      if (
        typeof value !== 'number' ||
        !Number.isFinite(value) ||
        value < 0 ||
        value > 1
      ) {
        throw new BadRequestException(
          'searchMinPeakScore must be a number from 0 to 1.',
        );
      }
      out.searchMinPeakScore = value;
    }

    if (out.samplingFrame !== undefined || out.frameOverlap !== undefined) {
      const samplingFrame = (out.samplingFrame ??
        factory.samplingFrame) as number;
      const frameOverlap = (out.frameOverlap ?? factory.frameOverlap) as number;
      if (samplingFrame + frameOverlap > limits.multiFrame) {
        throw new BadRequestException(
          `Frames per chunk plus frame overlap must be at most ${limits.multiFrame}.`,
        );
      }
    }

    return out as SettingsOverrides;
  }

  /** Keeps only stored values that are still valid, e.g. after a limit changed. */
  private sanitizeStored(stored: unknown): SettingsOverrides {
    if (!isPlainObject(stored)) return {};
    const factory = this.factory();
    try {
      return this.validate(stored, factory);
    } catch {
      // Fall through and keep whatever is still valid on its own.
    }
    const kept: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(stored)) {
      try {
        Object.assign(kept, this.validate({ [key]: value }, factory));
      } catch {
        this.logger.warn(`Ignoring invalid saved setting ${key}`);
      }
    }
    return kept as SettingsOverrides;
  }
}
