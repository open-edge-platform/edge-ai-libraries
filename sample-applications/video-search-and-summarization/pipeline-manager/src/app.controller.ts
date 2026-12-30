// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import {
  Body,
  Controller,
  Delete,
  Get,
  HttpCode,
  Param,
  Post,
  Put,
} from '@nestjs/common';
import { AppService } from './app.service';
import { ConfigService } from '@nestjs/config';
import { AppConfigService } from './video-upload/services/app-config.service';
import { FeaturesService } from './features/features.service';
import { FEATURE_STATE, Features, FeaturesRO } from './features/features.model';
import { SystemConfigWithMeta } from './video-upload/models/upload.model';
import {
  ApiBody,
  ApiCreatedResponse,
  ApiNoContentResponse,
  ApiOkResponse,
  ApiOperation,
  ApiParam,
  ApiTags,
} from '@nestjs/swagger';
import { SettingsService } from './settings/services/settings.service';
import {
  SettingsRO,
  SettingsROSwagger,
  SummaryPreset,
  SummaryPresetDTOSwagger,
} from './settings/models/settings.model';

export interface DeploymentModel {
  role: 'captioning' | 'summarization' | 'detection' | 'embedding';
  model: string | null;
  device: string | null;
}

@ApiTags('App')
@Controller('app')
export class AppController {
  constructor(
    private $appConfig: AppConfigService,
    private $feature: FeaturesService,
    private $settings: SettingsService,
    private $config: ConfigService,
  ) {}

  @Get('models')
  @ApiOperation({
    summary: 'List the models this deployment runs (read-only)',
  })
  @ApiOkResponse({ description: 'Models by role' })
  getModels(): DeploymentModel[] {
    const read = (key: string) => this.$config.get<string>(key) || null;
    const features = this.$feature.getFeatures();
    const models: DeploymentModel[] = [];
    if (features.summary === FEATURE_STATE.ON) {
      models.push(
        {
          role: 'captioning',
          model: read('openai.vlmCaptioning.modelName'),
          device: read('openai.vlmCaptioning.device'),
        },
        {
          role: 'summarization',
          model: read('openai.llmSummarization.modelName'),
          device: read('openai.llmSummarization.device'),
        },
        {
          role: 'detection',
          model: read('evam.model'),
          device: read('evam.device'),
        },
      );
    }
    if (features.search === FEATURE_STATE.ON) {
      models.push({
        role: 'embedding',
        model: read('search.embeddingModel'),
        device: read('search.embeddingDevice'),
      });
    }
    return models;
  }

  @Get('config')
  @ApiOperation({ summary: 'Get default system configuration' })
  @ApiOkResponse({ description: 'System configuration' })
  async getSystemConfig(): Promise<SystemConfigWithMeta> {
    return await this.$appConfig.systemConfigWithMeta();
  }

  @Get('features')
  @ApiOperation({ summary: 'Get enabled features' })
  @ApiOkResponse({ description: 'Feature flags', type: FeaturesRO })
  getFeatures(): Features {
    return this.$feature.getFeatures();
  }

  @Get('settings')
  @ApiOperation({ summary: 'Get the defaults used for new runs' })
  @ApiOkResponse({ type: SettingsROSwagger })
  getSettings(): SettingsRO {
    return this.$settings.view();
  }

  @Put('settings')
  @ApiOperation({
    summary: 'Replace the saved defaults',
    description:
      'Send every value to keep. Values equal to the deployment default are not stored; omitted values fall back to it.',
  })
  @ApiBody({ description: 'Partial SettingsValues' })
  @ApiOkResponse({ type: SettingsROSwagger })
  async updateSettings(@Body() body: unknown): Promise<SettingsRO> {
    return await this.$settings.update(body);
  }

  @Delete('settings')
  @ApiOperation({ summary: 'Restore the deployment defaults' })
  @ApiOkResponse({ type: SettingsROSwagger })
  async resetSettings(): Promise<SettingsRO> {
    return await this.$settings.reset();
  }

  @Get('settings/presets')
  @ApiOperation({ summary: 'List built-in and saved summary presets' })
  @ApiOkResponse({ type: [SummaryPresetDTOSwagger] })
  async listPresets(): Promise<SummaryPreset[]> {
    return await this.$settings.listPresets();
  }

  @Post('settings/presets')
  @ApiOperation({ summary: 'Save a summary preset' })
  @ApiBody({ type: SummaryPresetDTOSwagger })
  @ApiCreatedResponse({ type: SummaryPresetDTOSwagger })
  async createPreset(@Body() body: unknown): Promise<SummaryPreset> {
    return await this.$settings.createPreset(body);
  }

  @Delete('settings/presets/:presetId')
  @HttpCode(204)
  @ApiOperation({ summary: 'Delete a saved summary preset' })
  @ApiParam({ name: 'presetId', required: true })
  @ApiNoContentResponse({ description: 'Preset deleted' })
  async removePreset(@Param('presetId') presetId: string): Promise<void> {
    await this.$settings.removePreset(presetId);
  }
}
