// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Injectable, Optional } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { TemplateService } from 'src/language-model/services/template.service';
import { SystemConfig, SystemConfigWithMeta } from '../models/upload.model';
import { EVAMPipelines } from 'src/evam/models/evam.model';
import { EvamService } from 'src/evam/services/evam.service';
import { AudioService } from 'src/audio/services/audio.service';
import { lastValueFrom } from 'rxjs';
import { AudioModelRO } from 'src/audio/models/audio.model';
import { SettingsService } from 'src/settings/services/settings.service';
import { SettingsOverrides } from 'src/settings/models/settings.model';

const PROMPT_FIELDS = [
  'framePrompt',
  'summaryMapPrompt',
  'summaryReducePrompt',
  'summarySinglePrompt',
  'audioSummaryMapPrompt',
  'audioSummaryReducePrompt',
  'audioSummarySinglePrompt',
] as const;

@Injectable()
export class AppConfigService {
  constructor(
    private $config: ConfigService,
    private $template: TemplateService,
    private $evam: EvamService,
    private $audio: AudioService,
    @Optional() private $settings?: SettingsService,
  ) {
    this.$settings?.registerFactory(() => {
      const factory = this.factorySystemConfig();
      const prompts: SettingsOverrides = {};
      for (const key of PROMPT_FIELDS) {
        if (factory[key]) prompts[key] = factory[key];
      }
      return {
        ...prompts,
        frameOverlap: Number(factory.frameOverlap) || 0,
        evamPipeline: factory.evamPipeline,
        produceFinalSummary: factory.produceFinalSummary ?? true,
        audioUseFullTranscriptSummary:
          factory.audioUseFullTranscriptSummary ?? false,
      };
    });
  }

  private parseBoolean(value: unknown): boolean {
    if (typeof value === 'boolean') {
      return value;
    }
    if (typeof value === 'string') {
      return value.toLowerCase() === 'true';
    }
    return false;
  }

  /** Defaults from the environment and templates, before any saved overrides. */
  factorySystemConfig(): SystemConfig {
    const useCase = this.$config.get<string>('openai.usecase')!;
    const audioUseFullTranscriptSummary = this.parseBoolean(
      this.$config.get<string>('audio.useFullTranscriptSummary'),
    );
    const produceFinalSummary = this.parseBoolean(
      this.$config.get<string>('summary.produceFinalSummary'),
    );

    const systemConfig: SystemConfig = {
      frameOverlap: this.$config.get<number>(
        'openai.vlmCaptioning.frameOverlap',
      )!,
      evamPipeline: EVAMPipelines.OBJECT_DETECTION,
      multiFrame: this.$config.get<number>('openai.vlmCaptioning.multiFrame')!,
      audioUseFullTranscriptSummary,
      produceFinalSummary,
      framePrompt: this.$template.getTemplate(`${useCase}Frames`),
      summaryMapPrompt: this.$template.getTemplate(`${useCase}Summary`),
      summaryReducePrompt: this.$template.getTemplate(`${useCase}Reduce`),
      summarySinglePrompt: this.$template.getTemplate(`${useCase}Single`),
      audioSummaryMapPrompt:
        this.$template.getTemplate(`${useCase}AudioSummary`) ||
        this.$template.getTemplate('defaultAudioSummary'),
      audioSummaryReducePrompt:
        this.$template.getTemplate(`${useCase}AudioReduce`) ||
        this.$template.getTemplate('defaultAudioReduce'),
      audioSummarySinglePrompt:
        this.$template.getTemplate(`${useCase}AudioSingle`) ||
        this.$template.getTemplate('defaultAudioSingle'),
    };

    return systemConfig;
  }

  /** Defaults for a new summary, with the operator's saved overrides applied. */
  systemConfig(): SystemConfig {
    const config = this.factorySystemConfig();
    const overrides = this.$settings?.getOverrides() ?? {};

    for (const key of PROMPT_FIELDS) {
      if (overrides[key] !== undefined) config[key] = overrides[key];
    }
    if (overrides.frameOverlap !== undefined) {
      config.frameOverlap = overrides.frameOverlap;
    }
    if (overrides.evamPipeline !== undefined) {
      config.evamPipeline = overrides.evamPipeline;
    }
    if (overrides.produceFinalSummary !== undefined) {
      config.produceFinalSummary = overrides.produceFinalSummary;
    }
    if (overrides.audioUseFullTranscriptSummary !== undefined) {
      config.audioUseFullTranscriptSummary =
        overrides.audioUseFullTranscriptSummary;
    }
    return config;
  }

  async systemConfigWithMeta(): Promise<SystemConfigWithMeta> {
    const systemConfig = this.systemConfig();
    const evamPipelines = this.$evam.availablePipelines();

    let audioModels: AudioModelRO | null = null;

    try {
      const audioHost = this.$config.get<string>('audio.host');
      if (audioHost) {
        const res = await lastValueFrom(this.$audio.fetchModels());
        audioModels = res.data;
      }
    } catch (error) {
      console.log('Audio not available');
      console.log('Audio Error', error);
    }

    const config: SystemConfigWithMeta = {
      ...systemConfig,
      meta: { evamPipelines, audioModels: [] },
    };

    if (audioModels) {
      config.meta = {
        ...config.meta,
        defaultAudioModel: audioModels.default_model,
        audioModels: audioModels.models.map((m) => ({
          ...m,
          display_name: m.display_name.toLowerCase().includes('whisper')
            ? m.display_name
            : `Whisper ${m.display_name}`,
        })),
      };
    }

    return config;
  }
}
