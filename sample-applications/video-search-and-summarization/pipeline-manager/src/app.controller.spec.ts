// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Test, TestingModule } from '@nestjs/testing';
import { AppController } from './app.controller';
import { AppConfigService } from './video-upload/services/app-config.service';
import { FeaturesService } from './features/features.service';
import { SettingsService } from './settings/services/settings.service';
import { ConfigService } from '@nestjs/config';
import { FEATURE_STATE } from './features/features.model';

describe('AppController', () => {
  let appController: AppController;
  let appConfigService: AppConfigService;
  let mockFeaturesService: { getFeatures: jest.Mock };

  beforeEach(async () => {
    const mockAppConfigService = {
      systemConfigWithMeta: jest.fn().mockResolvedValue({
        version: '1.0.0',
        environment: 'development',
      }),
    };

    mockFeaturesService = {
      getFeatures: jest.fn().mockReturnValue({}),
    };
    const configValues: Record<string, string> = {
      'openai.vlmCaptioning.modelName': 'vlm-a',
      'openai.vlmCaptioning.device': 'GPU',
      'openai.llmSummarization.modelName': 'llm-a',
      'openai.llmSummarization.device': 'CPU',
      'evam.model': 'yolo',
      'evam.device': 'CPU',
      'search.embeddingModel': 'clip',
    };

    const app: TestingModule = await Test.createTestingModule({
      controllers: [AppController],
      providers: [
        {
          provide: AppConfigService,
          useValue: mockAppConfigService,
        },
        {
          provide: FeaturesService,
          useValue: mockFeaturesService,
        },
        {
          provide: SettingsService,
          useValue: { view: jest.fn() },
        },
        {
          provide: ConfigService,
          useValue: { get: (key: string) => configValues[key] },
        },
      ],
    }).compile();

    appController = app.get<AppController>(AppController);
    appConfigService = app.get<AppConfigService>(AppConfigService);
  });

  it('should be defined', () => {
    expect(appController).toBeDefined();
  });

  describe('getModels', () => {
    it('lists only the models of the enabled features', () => {
      mockFeaturesService.getFeatures.mockReturnValue({
        summary: FEATURE_STATE.ON,
        search: FEATURE_STATE.OFF,
      });
      expect(appController.getModels().map((m) => m.role)).toEqual([
        'captioning',
        'summarization',
        'detection',
      ]);

      mockFeaturesService.getFeatures.mockReturnValue({
        summary: FEATURE_STATE.OFF,
        search: FEATURE_STATE.ON,
      });
      expect(appController.getModels()).toEqual([
        { role: 'embedding', model: 'clip', device: null },
      ]);
    });
  });

  describe('getSystemConfig', () => {
    it('should return system configuration with metadata', async () => {
      const result = {
        version: '1.0.0',
        environment: 'development',
      };

      const response = await appController.getSystemConfig();
      expect(response).toEqual(result);
      expect(appConfigService.systemConfigWithMeta).toHaveBeenCalled();
    });
  });
});
