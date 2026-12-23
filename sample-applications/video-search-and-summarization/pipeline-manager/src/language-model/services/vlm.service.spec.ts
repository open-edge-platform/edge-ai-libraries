// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Test, TestingModule } from '@nestjs/testing';
import { VlmService } from './vlm.service';
import { DatastoreService } from 'src/datastore/services/datastore.service';
import { ConfigService } from '@nestjs/config';
import { TemplateService } from './template.service';
import { HttpsProxyAgent } from 'https-proxy-agent';
import { OpenAI } from 'openai';
import { OpenaiHelperService } from './openai-helper.service';
import { FeaturesService } from 'src/features/features.service';
import { InferenceCountService } from './inference-count.service';
import { CONFIG_STATE } from 'src/features/features.model';

// Mock OpenAI Client
jest.mock('openai', () => {
  return {
    OpenAI: jest.fn().mockImplementation(() => ({
      chat: {
        completions: {
          create: jest.fn().mockResolvedValue({
            choices: [{ message: { content: 'Mocked response content' } }],
          }),
        },
      },
      models: {
        list: jest.fn().mockResolvedValue({
          data: [{ id: 'gpt-4-vision-preview' }],
        }),
      },
    })),
  };
});

// Mock HttpsProxyAgent
jest.mock('https-proxy-agent', () => ({
  HttpsProxyAgent: jest.fn().mockImplementation(() => ({})),
}));

describe('VlmService', () => {
  let service: VlmService;
  let datastoreService: DatastoreService;
  let configService: ConfigService;
  let templateService: TemplateService;
  let mockFetch: jest.Mock;
  let mockSelectModel: jest.Mock;

  // Mock config values
    const mockConfigValues = {
    'openai.vlmCaptioning.apiKey': 'test-api-key',
    'openai.vlmCaptioning.apiBase': 'https://api.openai.com/v1',
    'openai.vlmCaptioning.device': 'CPU',
    'openai.vlmCaptioning.modelsAPI': 'v1/config',
    'openai.vlmCaptioning.modelName': undefined,
    'openai.llmSummarization.modelName': undefined,
    'proxy.noProxy': '',
    'proxy.url': 'http://proxy.example.com:8080',
    'openai.vlmCaptioning.defaults.doSample': true,
    'openai.vlmCaptioning.defaults.seed': 42,
    'openai.vlmCaptioning.defaults.temperature': 0.7,
    'openai.vlmCaptioning.defaults.topP': 0.9,
    'openai.vlmCaptioning.defaults.presencePenalty': 0.5,
      'openai.vlmCaptioning.defaults.frequencyPenalty': 0.5,
      'openai.vlmCaptioning.defaults.maxCompletionTokens': 500,
      'datastore.bucketName': 'video-summary',
    };

  const mockConfigGet = (key: string) => {
    return mockConfigValues[key];
  };

  beforeEach(async () => {
    mockFetch = jest.fn().mockResolvedValue({
      ok: true,
      json: () =>
        Promise.resolve({
          'gpt-4-vision-preview': {
            model_version_status: [
              {
                version: '1.0',
                state: 'AVAILABLE',
                status: {
                  error_code: '',
                  error_message: '',
                },
              },
            ],
          },
        }),
    });
    global.fetch = mockFetch;
    mockSelectModel = jest.fn(({ availableModels, configuredModelName }) => {
      return configuredModelName ?? availableModels[0];
    });

    // Create mocks
    const mockDatastoreService = {
      getFile: jest.fn().mockResolvedValue(Buffer.from('test-image-data')),
      getObjectRelativePath: jest
        .fn()
        .mockImplementation((objectName = '') => `/video-summary/${objectName}`),
    };

    const mockConfigService = {
      get: jest.fn().mockImplementation(mockConfigGet),
    };

    const mockTemplateService = {
      getFrameCaptionTemplateWithoutObjects: jest.fn().mockReturnValue('Describe this image:'),
      getMultipleFrameCaptionTemplateWithoutObjects: jest.fn().mockReturnValue('Describe these images:'),
      getCaptionsSummarizeTemplate: jest
        .fn()
        .mockReturnValue('Summarize sequential frame captions:\n\n%data%'),
      createUserQuery: jest
        .fn()
        .mockImplementation((template: string, data: string | string[]) =>
          template.replaceAll(
            '%data%',
            Array.isArray(data) ? data.join('\n\n') : data,
          ),
        ),
    };

    const mockOpenaiHelper = {
      initializeClient: jest.fn().mockReturnValue({
        client: new (OpenAI as any)(),
        openAiConfig: { baseURL: 'https://api.openai.com/v1' },
        proxyAgent: {},
      }),
      getConfigUrl: jest.fn().mockReturnValue('https://api.openai.com/v1/config'),
      selectModel: mockSelectModel,
    };

    const mockFeaturesService = {
      hasFeature: jest.fn().mockReturnValue(true),
    };

    const mockInferenceCountService = {
      setVlmConfig: jest.fn(),
      incrementVlmProcessCount: jest.fn(),
      decrementVlmProcessCount: jest.fn(),
    };

    const module: TestingModule = await Test.createTestingModule({
      providers: [
        VlmService,
        { provide: DatastoreService, useValue: mockDatastoreService },
        { provide: ConfigService, useValue: mockConfigService },
  { provide: TemplateService, useValue: mockTemplateService },
  { provide: OpenaiHelperService, useValue: mockOpenaiHelper },
  { provide: FeaturesService, useValue: mockFeaturesService },
  { provide: InferenceCountService, useValue: mockInferenceCountService },
      ],
    }).compile();

    service = module.get<VlmService>(VlmService);
    datastoreService = module.get(DatastoreService);
    configService = module.get(ConfigService);
    templateService = module.get(TemplateService);

    // Reset calls between tests
    jest.clearAllMocks();
  });

  it('should be defined', () => {
    expect(service).toBeDefined();
  });

  describe('initialization', () => {
    it('should initialize the OpenAI client correctly', async () => {
      // Force initialization
      await (service as any).initialize();

  // Check that the OpenaiHelper.initializeClient was called and inference config set
  expect((service as any).$openAiHelper.initializeClient).toHaveBeenCalledWith('test-api-key', 'https://api.openai.com/v1');
  expect((service as any).$inferenceCount.setVlmConfig).toHaveBeenCalled();
    });

    it('should set the model from the available models', async () => {
      // Force initialization
      await (service as any).initialize();

      // Check if the model was set correctly
      expect(service.model).toBe('gpt-4-vision-preview');
    });

    it('should fallback to models list when config discovery fails', async () => {
      mockFetch.mockRejectedValueOnce(new Error('config unavailable'));

      await (service as any).initialize();

      expect(service.model).toBe('gpt-4-vision-preview');
      expect(service.client.models.list).toHaveBeenCalled();
    });

    it('should reject llm-only single model selection for captioning', async () => {
      jest.spyOn(configService, 'get').mockImplementation((key) => {
        if (key === 'openai.llmSummarization.modelName') {
          return 'gpt-4-vision-preview';
        }
        return mockConfigValues[key];
      });
      mockSelectModel.mockImplementation(() => {
        throw new Error(
          'VLM captioning requires VLM_MODEL_NAME when OVMS is configured with only the LLM model.',
        );
      });

      await expect((service as any).initialize()).rejects.toThrow(
        'Open AI fetch models failed',
      );
    });

    it('should set serviceReady to true after successful initialization', async () => {
      // Force initialization
      await (service as any).initialize();

      // Check if serviceReady was set to true
      expect(service.serviceReady).toBe(true);
    });

    it('should set up proxy if URL is provided and host is not in noProxy', async () => {
      // Force initialization
      await (service as any).initialize();

  // Ensure OpenaiHelper initializeClient was invoked (it handles proxy internally)
  expect((service as any).$openAiHelper.initializeClient).toHaveBeenCalled();
    });
  });

  describe('defaultParams', () => {
    it('should return default parameters from config', () => {
      const params = (service as any).defaultParams();

      expect(params).toEqual({
        do_sample: true,
        seed: 42,
        chat_template_kwargs: { enable_thinking: false },
        temperature: 0.7,
        top_p: 0.9,
        presence_penalty: 0.5,
        frequency_penalty: 0.5,
        max_completion_tokens: 500,
        max_tokens: 500,
      });
    });

    it('should handle missing config values', () => {
      // Mock config to return null for some values
      jest.spyOn(configService, 'get').mockImplementation((key) => {
        if (key === 'openai.vlmCaptioning.defaults.doSample') return null;
        return mockConfigValues[key];
      });

      const params = (service as any).defaultParams();
      expect(params.do_sample).toBeUndefined();
    });

    it('should not send chat_template_kwargs to vLLM', () => {
      jest.spyOn(configService, 'get').mockImplementation((key) => {
        if (key === 'openai.vlmCaptioning.useVLLM') return 'CONFIG_ON';
        return mockConfigValues[key];
      });

      const params = (service as any).defaultParams();
      expect(params).not.toHaveProperty('chat_template_kwargs');
      expect(params).not.toHaveProperty('do_sample');
    });
  });

  describe('runTextOnlyInference', () => {
    it('should call OpenAI chat completions with correct parameters', async () => {
      const user_query = 'What is in this image?';
      const result = await service.runTextOnlyInference(user_query);

      expect(service.client.chat.completions.create).toHaveBeenCalledWith({
        messages: [
          {
            role: 'user',
            content: user_query,
          },
        ],
        model: expect.any(String),
        do_sample: true,
        seed: 42,
        chat_template_kwargs: { enable_thinking: false },
        temperature: 0.7,
        top_p: 0.9,
        presence_penalty: 0.5,
        frequency_penalty: 0.5,
        max_completion_tokens: 500,
        max_tokens: 500,
      });
      
      expect(result).toBe('Mocked response content');
    });
  });

  describe('getInferenceConfig', () => {
    it('should return model info with device and model name', () => {
      service.model = 'gpt-4-vision-preview';
      const modelInfo = service.getInferenceConfig();
      
      expect(modelInfo).toEqual({
        device: 'CPU',
        model: 'gpt-4-vision-preview',
      });
    });
  });

  describe('imageInference', () => {
    it('should pass direct URLs for multiple images', async () => {
      const userQuery = 'What is in this image?';
      const imageUri = ['https://example.com/image1.jpg', 'https://example.com/image2.jpg'];
      
      const result = await service.imageInference(userQuery, imageUri);
      
      // Both OVMS and vLLM now use direct URLs (OVMS via --allowed_media_domains)
      expect(service.client.chat.completions.create).toHaveBeenCalledWith({
        messages: [
          {
            role: 'user',
            content: [
              { type: 'text', text: userQuery },
              { type: 'image_url', image_url: { url: 'https://example.com/image1.jpg' } },
              { type: 'image_url', image_url: { url: 'https://example.com/image2.jpg' } },
            ],
          },
        ],
        model: service.model,
        do_sample: true,
        seed: 42,
        chat_template_kwargs: { enable_thinking: false },
        temperature: 0.7,
        top_p: 0.9,
        presence_penalty: 0.5,
        frequency_penalty: 0.5,
        max_completion_tokens: 500,
        max_tokens: 500,
      });
      
      expect(result).toBe('Mocked response content');
    });

    it('should pass direct URL for single image', async () => {
      const userQuery = 'What is in this image?';
      const imageUri = ['https://example.com/image1.jpg'];
      
      const result = await service.imageInference(userQuery, imageUri);
      
      expect(service.client.chat.completions.create).toHaveBeenCalledWith({
        messages: [
          {
            role: 'user',
            content: [
              { type: 'text', text: userQuery },
              { type: 'image_url', image_url: { url: 'https://example.com/image1.jpg' } },
            ],
          },
        ],
        model: service.model,
        do_sample: true,
        seed: 42,
        chat_template_kwargs: { enable_thinking: false },
        temperature: 0.7,
        top_p: 0.9,
        presence_penalty: 0.5,
        frequency_penalty: 0.5,
        max_completion_tokens: 500,
        max_tokens: 500,
      });
      
      expect(result).toBe('Mocked response content');
    });

    it('should handle errors during image inference', async () => {
      jest.spyOn(service.client.chat.completions, 'create').mockRejectedValueOnce(new Error('API error'));
      
      const userQuery = 'What is in this image?';
      const imageUri = ['https://example.com/image.jpg'];
      
      await expect(service.imageInference(userQuery, imageUri)).rejects.toThrow('API error');
    });
  });

  describe('videoInference', () => {
    it('should send the frames as one video_url frame array', async () => {
      const frames = ['https://example.com/f1.jpg', 'https://example.com/f2.jpg'];

      const result = await service.videoInference('Describe the clip', frames);

      expect(service.client.chat.completions.create).toHaveBeenCalledWith(
        expect.objectContaining({
          messages: [
            {
              role: 'user',
              content: [
                { type: 'text', text: 'Describe the clip' },
                { type: 'video_url', video_url: { url: frames } },
              ],
            },
          ],
        }),
      );
      expect(result).toBe('Mocked response content');
    });
  });

  describe('runSingleImage', () => {
    it('should encode image to base64 and call OpenAI API', async () => {
      jest
        .spyOn(service as any, 'encodeBase64ContentFromUrl')
        .mockResolvedValueOnce('base64-encoded-image');
      
      const params = {
        fileNameOrUrl: 'test-image.jpg',
      };
      
      await service.runSingleImage(params);
      
      expect((service as any).encodeBase64ContentFromUrl).toHaveBeenCalledWith('test-image.jpg');
      
      // Check if the OpenAI API was called with the correct parameters
      expect(service.client.chat.completions.create).toHaveBeenCalledWith({
        messages: [
          {
            role: 'user',
            content: [
              { type: 'text', text: 'Describe this image:' },
              { type: 'image_url', image_url: { url: 'data:image/jpeg;base64,base64-encoded-image' } },
            ],
          },
        ],
        model: expect.any(String),
        do_sample: true,
        seed: 42,
        chat_template_kwargs: { enable_thinking: false },
        temperature: 0.7,
        top_p: 0.9,
        presence_penalty: 0.5,
        frequency_penalty: 0.5,
        max_completion_tokens: 500,
        max_tokens: 500,
      });
    });

    it('should use custom user query when provided', async () => {
      jest
        .spyOn(service as any, 'encodeBase64ContentFromUrl')
        .mockResolvedValueOnce('base64-encoded-image');
      
      const params = {
        user_query: 'Custom query about this image:',
        fileNameOrUrl: 'test-image.jpg',
      };
      
      await service.runSingleImage(params);
      
      // Check if the OpenAI API was called with the custom query
      expect(service.client.chat.completions.create).toHaveBeenCalledWith(
        expect.objectContaining({
          messages: [
            {
              role: 'user',
              content: [
                { type: 'text', text: 'Custom query about this image:' },
                { type: 'image_url', image_url: { url: expect.stringContaining('base64-encoded-image') } },
              ],
            },
          ],
        })
      );
    });
  });


  describe('runMultiImage', () => {
    it('should encode multiple images and call OpenAI API', async () => {
      jest.spyOn(service as any, 'encodeBase64ContentFromUrl')
        .mockResolvedValueOnce('base64-encoded-image1')
        .mockResolvedValueOnce('base64-encoded-image2');
      
      const params = {
        fileNameOrUrl: ['image1.jpg', 'image2.jpg'],
      };
      
      await service.runMultiImage(params);
      
      // Check if the encodeBase64ContentFromUrl was called for each image
      expect((service as any).encodeBase64ContentFromUrl).toHaveBeenCalledTimes(2);
      expect((service as any).encodeBase64ContentFromUrl).toHaveBeenCalledWith('image1.jpg');
      expect((service as any).encodeBase64ContentFromUrl).toHaveBeenCalledWith('image2.jpg');
      
      // Check if the OpenAI API was called with the correct parameters
      expect(service.client.chat.completions.create).toHaveBeenCalledWith(
        expect.objectContaining({
          messages: [
            {
              role: 'user',
              content: expect.arrayContaining([
                { type: 'text', text: 'Describe these images:' },
                { type: 'image_url', image_url: { url: 'data:image/jpeg;base64,base64-encoded-image1' } },
                { type: 'image_url', image_url: { url: 'data:image/jpeg;base64,base64-encoded-image2' } },
              ]),
            },
          ],
        })
      );
    });
  });

  describe('encodeBase64ContentFromUrl', () => {
    it('should resolve datastore object names from datastore URLs', () => {
      const result = (service as any).getObjectNameFromUrl(
        'http://minio-service:80/video-summary/test%20object/frame.jpg',
      );
      expect(result).toBe('test object/frame.jpg');
    });

    it('should load image bytes from datastore and base64 encode them', async () => {
      jest
        .spyOn(datastoreService, 'getFile')
        .mockResolvedValueOnce('/tmp/test-image.jpg');
      mockFetch.mockReset();
      const readFileSpy = jest
        .spyOn(require('node:fs/promises'), 'readFile')
        .mockResolvedValueOnce(Buffer.from('test-image-data'));

      const result = await (service as any).encodeBase64ContentFromUrl(
        'http://minio-service:80/video-summary/test-image.jpg',
      );

      expect(datastoreService.getFile).toHaveBeenCalledWith('test-image.jpg');
      expect(readFileSpy).toHaveBeenCalledWith('/tmp/test-image.jpg');
      expect(result).toBe(Buffer.from('test-image-data').toString('base64'));
      readFileSpy.mockRestore();
    });

    it('should handle error when fetching content fails', async () => {
      jest
        .spyOn(datastoreService, 'getFile')
        .mockRejectedValueOnce(new Error('failed'));

      await expect(
        (service as any).encodeBase64ContentFromUrl('test-image.jpg'),
      ).rejects.toThrow('Failed to fetch content');
    });
  });
});
