// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Test, TestingModule } from '@nestjs/testing';
import { ChunkingService } from './chunking.service';
import { StateService } from '../services/state.service';
import { VlmService } from '../../language-model/services/vlm.service';
import { EventEmitter2 } from '@nestjs/event-emitter';
import { DatastoreService } from '../../datastore/services/datastore.service';
import { TemplateService } from '../../language-model/services/template.service';
import { ConfigService } from '@nestjs/config';
import { PipelineEvents, VideoEvents } from '../../events/Pipeline.events';
import { throwError } from 'rxjs';
import { StateActionStatus } from '../models/state.model';
import { DataPrepShimService } from '../../data-prep/services/data-prep-shim.service';
import { FeaturesService } from '../../features/features.service';
import { InferenceCountService } from '../../language-model/services/inference-count.service';

describe('ChunkingService', () => {
  let service: ChunkingService;
  let stateService: jest.Mocked<StateService>;
  let vlmService: jest.Mocked<VlmService>;
  let eventEmitter: jest.Mocked<EventEmitter2>;
  let datastoreService: jest.Mocked<DatastoreService>;
  let templateService: jest.Mocked<TemplateService>;
  let configService: jest.Mocked<ConfigService>;
  let dataPrepShimService: jest.Mocked<DataPrepShimService>;
  let featuresService: jest.Mocked<FeaturesService>;
  let inferenceCountService: jest.Mocked<InferenceCountService>;

  const mockStateId = 'test-state-id';
  const mockFrameIds = ['1', '2', '3'];
  const mockQueueKey = mockFrameIds.join('#');
  let vlmSlots = 1;

  const job = (
    stateId: string,
    frames: string[],
    extra: Partial<{ order: number; attempts: number; notBefore: number }> = {},
  ) => ({
    stateId,
    frames,
    queueKey: frames.join('#'),
    order: 0,
    startFrame: Math.min(...frames.map(Number)),
    attempts: 0,
    notBefore: 0,
    ...extra,
  });

  const flush = () => new Promise((resolve) => setImmediate(resolve));

  beforeEach(async () => {
    vlmSlots = 1;
    // Create mocks for all dependencies
    const stateMock = {
      fetch: jest.fn(),
      fetchFrame: jest.fn(),
      addFrameSummary: jest.fn(),
      updateFrameSummary: jest.fn(),
      addImageInferenceConfig: jest.fn(),
      searchEmbeddingsCreated: jest.fn(),
    };

    const vlmMock = {
      serviceReady: true,
      imageInference: jest.fn(),
      videoInference: jest.fn(),
      getInferenceConfig: jest.fn().mockReturnValue({
        model: 'test-model',
        device: 'test-device',
      }),
    };

    const eventEmitterMock = {
      emit: jest.fn(),
    };

    const datastoreMock = {
      getWithURL: jest.fn().mockReturnValue('http://example.com/image.jpg'),
      bucket: 'test-bucket',
    };

    const templateMock = {
      getTemplate: jest.fn(),
      addDetectedObjects: jest.fn().mockImplementation((prompt, objects) => {
        return `${prompt} with objects: ${Array.from(objects).join(', ')}`;
      }),
      addAudioTranscripts: jest.fn().mockImplementation((prompt, transcripts) => {
        return `${prompt}\nAudio transcripts for this chunk of video:\n${transcripts}`;
      }),
    };

    const configMock = {
      get: jest.fn().mockImplementation((key) => {
        if (key === 'openai.vlmCaptioning.concurrent') return 2;
        if (key === 'openai.usecase') return 'default';
        return null;
      }),
    };

    const dataPrepShimMock = {
      createEmbeddingsFromSummary: jest.fn().mockReturnValue({
        subscribe: jest.fn().mockImplementation((observer) => {
          observer.next();
          return { unsubscribe: jest.fn() };
        }),
      }),
    };

    const featuresMock = {
      hasFeature: jest.fn().mockReturnValue(false),
      embedsChunkCaptions: jest.fn().mockReturnValue(false),
    };

    // Slots track the captions in flight, as imageInference does for real.
    const inferenceCountMock = {
      hasVlmSlots: jest.fn(() => service.processing.length < vlmSlots),
      shouldVlmYieldToLlm: jest.fn().mockReturnValue(false),
    };

    const module: TestingModule = await Test.createTestingModule({
      providers: [
        ChunkingService,
        { provide: StateService, useValue: stateMock },
        { provide: VlmService, useValue: vlmMock },
        { provide: EventEmitter2, useValue: eventEmitterMock },
        { provide: DatastoreService, useValue: datastoreMock },
        { provide: TemplateService, useValue: templateMock },
        { provide: ConfigService, useValue: configMock },
        { provide: DataPrepShimService, useValue: dataPrepShimMock },
        { provide: FeaturesService, useValue: featuresMock },
        { provide: InferenceCountService, useValue: inferenceCountMock },
      ],
    }).compile();

    service = module.get<ChunkingService>(ChunkingService);
    // Dispatch is driven explicitly by the tests.
    jest.spyOn(service, 'scheduleDispatch').mockImplementation();
    stateService = module.get(StateService) as jest.Mocked<StateService>;
    vlmService = module.get(VlmService) as jest.Mocked<VlmService>;
    eventEmitter = module.get(EventEmitter2) as jest.Mocked<EventEmitter2>;
    datastoreService = module.get(
      DatastoreService,
    ) as jest.Mocked<DatastoreService>;
    templateService = module.get(
      TemplateService,
    ) as jest.Mocked<TemplateService>;
    configService = module.get(ConfigService) as jest.Mocked<ConfigService>;
    dataPrepShimService = module.get(
      DataPrepShimService,
    ) as jest.Mocked<DataPrepShimService>;
    featuresService = module.get(
      FeaturesService,
    ) as jest.Mocked<FeaturesService>;
    inferenceCountService = module.get(
      InferenceCountService,
    ) as jest.Mocked<InferenceCountService>;
  });

  it('should be defined', () => {
    expect(service).toBeDefined();
  });

  describe('prepareFrames', () => {
    const mockState = {
      stateId: mockStateId,
      status: { chunking: StateActionStatus.IN_PROGRESS },
      frames: {
        '1': { frameId: '1' },
        '2': { frameId: '2' },
        '3': { frameId: '3' },
        '4': { frameId: '4' },
        '5': { frameId: '5' },
        '6': { frameId: '6' },
      },
      systemConfig: {
        multiFrame: 3,
        frameOverlap: 1,
      },
      userInputs: {
        samplingFrame: 6,
      },
    };

    beforeEach(() => {
      jest.spyOn(service, 'addChunk').mockImplementation();
    });

    it('should prepare frames in correct chunks based on multiFrame and overlap settings', () => {
      stateService.fetch.mockReturnValue(mockState as any);

      service.prepareFrames([mockStateId]);

      expect(service.addChunk).toHaveBeenCalledTimes(3);
      expect(service.addChunk).toHaveBeenNthCalledWith(1, mockStateId, [
        '1',
        '2',
        '3',
      ]);
      expect(service.addChunk).toHaveBeenNthCalledWith(2, mockStateId, [
        '2',
        '3',
        '4',
        '5',
      ]);
      expect(service.addChunk).toHaveBeenNthCalledWith(3, mockStateId, [
        '4',
        '5',
        '6',
      ]);
    });

    it('should window the same way when the settings arrive as strings', () => {
      stateService.fetch.mockReturnValue({
        ...mockState,
        systemConfig: { multiFrame: '3', frameOverlap: '1' },
        userInputs: { samplingFrame: '6' },
      } as any);

      service.prepareFrames([mockStateId]);

      expect(service.addChunk).toHaveBeenCalledTimes(3);
      expect(service.addChunk).toHaveBeenNthCalledWith(2, mockStateId, [
        '2',
        '3',
        '4',
        '5',
      ]);
    });

    it('should order frames numerically, not lexically', () => {
      const frames = Object.fromEntries(
        Array.from({ length: 11 }, (_, i) => [
          `${i + 1}`,
          { frameId: `${i + 1}` },
        ]),
      );
      stateService.fetch.mockReturnValue({
        ...mockState,
        frames,
        systemConfig: { multiFrame: 11, frameOverlap: 0 },
        userInputs: { samplingFrame: 11 },
      } as any);

      service.prepareFrames([mockStateId]);

      expect(service.addChunk).toHaveBeenCalledWith(
        mockStateId,
        ['1', '2', '3', '4', '5', '6', '7', '8', '9', '10', '11'],
      );
    });

    it('should handle empty state gracefully', () => {
      stateService.fetch.mockReturnValue(undefined);

      service.prepareFrames([mockStateId]);

      expect(service.addChunk).not.toHaveBeenCalled();
    });

    it('should handle state with no frames gracefully', () => {
      stateService.fetch.mockReturnValue({
        ...mockState,
        frames: {},
      } as any);

      service.prepareFrames([mockStateId]);

      expect(service.addChunk).not.toHaveBeenCalled();
    });

    it('should trigger the summary when nothing is left to caption', () => {
      stateService.fetch.mockReturnValue({
        ...mockState,
        frames: {},
      } as any);

      service.prepareFrames([mockStateId]);

      expect(eventEmitter.emit).toHaveBeenCalledWith(
        PipelineEvents.SUMMARY_TRIGGER,
        { stateId: mockStateId },
      );
    });

    it('should process multiple states', () => {
      const secondStateId = 'second-state-id';
      stateService.fetch.mockImplementation((stateId) => {
        if (stateId === mockStateId) {
          return mockState as any;
        } else if (stateId === secondStateId) {
          return {
            status: { chunking: StateActionStatus.IN_PROGRESS },
            frames: {
              '1': { frameId: '1' },
              '2': { frameId: '2' },
            },
            systemConfig: {
              multiFrame: 2,
              frameOverlap: 0,
            },
            userInputs: {
              samplingFrame: 2,
            },
          } as any;
        }
        return undefined;
      });

      service.prepareFrames([mockStateId, secondStateId]);

      expect(service.addChunk).toHaveBeenCalledTimes(4); // 3 from first state + 1 from second state
    });
  });

  describe('framesAdded (captioning during ingestion)', () => {
    const progressiveState = (
      frameIds: string[],
      extra: Record<string, unknown> = {},
    ) =>
      ({
        stateId: mockStateId,
        status: { chunking: StateActionStatus.IN_PROGRESS },
        frames: Object.fromEntries(
          frameIds.map((frameId) => [frameId, { frameId }]),
        ),
        systemConfig: { multiFrame: 2, frameOverlap: 0 },
        userInputs: { samplingFrame: 2 },
        ...extra,
      }) as any;

    beforeEach(() => {
      jest.spyOn(service, 'addChunk').mockImplementation();
    });

    it('queues only complete windows of the gap-free frame prefix', () => {
      stateService.fetch.mockReturnValue(progressiveState(['1', '2', '3', '5']));

      service.framesAdded(mockStateId);

      expect(service.addChunk).toHaveBeenCalledTimes(1);
      expect(service.addChunk).toHaveBeenCalledWith(mockStateId, ['1', '2']);
    });

    it('waits for the transcript before captioning when audio is enabled', () => {
      stateService.fetch.mockReturnValue(
        progressiveState(['1', '2'], {
          systemConfig: { multiFrame: 2, frameOverlap: 0, audioModel: 'w' },
          audio: { status: StateActionStatus.IN_PROGRESS },
        }),
      );

      service.framesAdded(mockStateId);
      expect(service.addChunk).not.toHaveBeenCalled();

      stateService.fetch.mockReturnValue(
        progressiveState(['1', '2'], {
          systemConfig: { multiFrame: 2, frameOverlap: 0, audioModel: 'w' },
          audio: { status: StateActionStatus.COMPLETE },
        }),
      );
      service.queueStatusChanged([mockStateId]);
      expect(service.addChunk).toHaveBeenCalledWith(mockStateId, ['1', '2']);
    });

    it('ignores a state whose ingestion failed', () => {
      stateService.fetch.mockReturnValue(
        progressiveState(['1', '2'], {
          status: { chunking: StateActionStatus.ERROR },
        }),
      );

      service.framesAdded(mockStateId);

      expect(service.addChunk).not.toHaveBeenCalled();
    });
  });

  describe('addChunk', () => {
    it('should add a chunk to the waiting queue and call state service', () => {
      stateService.fetch.mockReturnValue({
        createdAt: '2026-01-01T00:00:00.000Z',
        frameSummaries: {},
      } as any);

      service.addChunk(mockStateId, mockFrameIds);

      expect(service.waiting).toEqual([
        job(mockStateId, mockFrameIds, {
          order: Date.parse('2026-01-01T00:00:00.000Z'),
        }),
      ]);
      expect(stateService.addFrameSummary).toHaveBeenCalledWith(
        mockStateId,
        mockFrameIds,
      );
    });

    it('should not queue the same window twice', () => {
      stateService.fetch.mockReturnValue({ frameSummaries: {} } as any);

      service.addChunk(mockStateId, mockFrameIds);
      service.addChunk(mockStateId, mockFrameIds);

      expect(service.waiting).toHaveLength(1);
    });

    it.each([
      StateActionStatus.COMPLETE,
      StateActionStatus.IN_PROGRESS,
      StateActionStatus.ERROR,
    ])('should not requeue a window whose caption is %s', (status) => {
      stateService.fetch.mockReturnValue({
        frameSummaries: { [mockQueueKey]: { status } },
      } as any);

      service.addChunk(mockStateId, mockFrameIds);

      expect(service.waiting).toHaveLength(0);
      expect(stateService.addFrameSummary).not.toHaveBeenCalled();
    });
  });

  describe('checkProcessing', () => {
    const mockState = {
      stateId: mockStateId,
      status: { chunking: StateActionStatus.IN_PROGRESS },
      systemConfig: {
        framePrompt: 'Describe this frame:',
      },
      userInputs: {
        chunkDuration: 30,
        samplingFrame: 10,
      },
      audio: undefined,
    };

    const mockFrame = {
      frameId: '1',
      frameUri: 'test-frame-uri',
    };

    const startedStates = () =>
      vlmService.imageInference.mock.calls.map(
        (_, index) => service.processing[index]?.stateId,
      );

    beforeEach(() => {
      service.waiting = [];
      service.processing = [];

      stateService.fetch.mockReturnValue(mockState as any);
      stateService.fetchFrame.mockImplementation(
        (_stateId, frameId) => ({ ...mockFrame, frameId }) as any,
      );

      // Never settles unless a test says otherwise, so jobs stay in flight.
      vlmService.imageInference.mockReturnValue(new Promise(() => {}));
    });

    it('should not process anything when no items in waiting queue', () => {
      service.checkProcessing();
      expect(vlmService.imageInference).not.toHaveBeenCalled();
    });

    it('should not process when service is not ready', () => {
      service.waiting = [job(mockStateId, mockFrameIds)];
      vlmService.serviceReady = false;

      service.checkProcessing();

      expect(vlmService.imageInference).not.toHaveBeenCalled();
      expect(service.processing).toHaveLength(0);
    });

    it('should process a frame from the waiting queue', () => {
      service.waiting = [job(mockStateId, mockFrameIds)];

      service.checkProcessing();

      expect(service.processing).toHaveLength(1);
      expect(service.waiting).toHaveLength(0);
      expect(eventEmitter.emit).toHaveBeenCalledWith(
        PipelineEvents.FRAME_CAPTION_PROCESSING,
        expect.objectContaining({
          stateId: mockStateId,
          frameIds: mockFrameIds,
        }),
      );
      expect(vlmService.imageInference).toHaveBeenCalled();
      expect(stateService.addImageInferenceConfig).toHaveBeenCalled();
    });

    it('should fill every free slot in one pass', () => {
      vlmSlots = 2;
      service.waiting = [
        job('state1', ['1']),
        job('state2', ['2']),
        job('state3', ['3']),
      ];

      service.checkProcessing();

      expect(service.processing).toHaveLength(2);
      expect(service.waiting).toHaveLength(1);
    });

    it('should alternate between requests under the fair policy', () => {
      vlmSlots = 4;
      service.waiting = [
        job('A', ['1'], { order: 1 }),
        job('A', ['2'], { order: 1 }),
        job('A', ['3'], { order: 1 }),
        job('B', ['1'], { order: 2 }),
      ];

      service.checkProcessing();

      expect(startedStates()).toEqual(['A', 'B', 'A', 'A']);
      expect(service.processing.map((el) => el.startFrame)).toEqual([
        1, 1, 2, 3,
      ]);
    });

    it('should finish the oldest request first under the fifo policy', () => {
      vlmSlots = 3;
      (service as any).policy = 'fifo';
      service.waiting = [
        job('B', ['1'], { order: 2 }),
        job('A', ['2'], { order: 1 }),
        job('A', ['1'], { order: 1 }),
      ];

      service.checkProcessing();

      expect(service.processing.map((el) => [el.stateId, el.startFrame])).toEqual(
        [
          ['A', 1],
          ['A', 2],
          ['B', 1],
        ],
      );
    });

    it('should skip jobs that are backing off or yielding to the LLM', () => {
      vlmSlots = 3;
      inferenceCountService.shouldVlmYieldToLlm.mockImplementation(
        (order) => order >= 3,
      );
      service.waiting = [
        job('A', ['1'], { order: 1, notBefore: Date.now() + 60_000 }),
        job('B', ['1'], { order: 2 }),
        job('C', ['1'], { order: 3 }),
      ];

      service.checkProcessing();

      expect(service.processing.map((el) => el.stateId)).toEqual(['B']);
      expect(service.waiting).toHaveLength(2);
    });

    it('should handle audio transcript integration when available', () => {
      const stateWithAudio = {
        ...mockState,
        audio: {
          transcript: [
            {
              id: '1',
              startTime: '00:00:03,000',
              endTime: '00:00:03,000',
              startSeconds: 3,
              endSeconds: 3,
              text: 'Test transcript',
            },
          ],
        },
      };
      stateService.fetch.mockReturnValue(stateWithAudio as any);
      service.waiting = [job(mockStateId, ['1'])];

      service.checkProcessing();

      expect(vlmService.imageInference).toHaveBeenCalledWith(
        expect.stringContaining('Audio transcripts for this chunk of video:'),
        expect.anything(),
      );
    });

    it('should requeue a failed caption with a backoff', async () => {
      service.waiting = [job(mockStateId, mockFrameIds)];
      vlmService.imageInference.mockRejectedValue(new Error('Test error'));

      service.checkProcessing();
      await flush();

      expect(service.processing).toHaveLength(0);
      expect(service.waiting).toHaveLength(1);
      expect(service.waiting[0].attempts).toBe(1);
      expect(service.waiting[0].notBefore).toBeGreaterThan(Date.now());
      expect(stateService.updateFrameSummary).toHaveBeenCalledWith(
        mockStateId,
        mockQueueKey,
        StateActionStatus.READY,
      );
      expect(eventEmitter.emit).not.toHaveBeenCalledWith(
        PipelineEvents.FRAME_CAPTION_COMPLETE,
        expect.anything(),
      );
    });

    it('should treat an empty caption as a failure', async () => {
      service.waiting = [job(mockStateId, mockFrameIds)];
      vlmService.imageInference.mockResolvedValue('   ');

      service.checkProcessing();
      await flush();

      expect(service.waiting[0]?.attempts).toBe(1);
      expect(eventEmitter.emit).not.toHaveBeenCalledWith(
        PipelineEvents.FRAME_CAPTION_COMPLETE,
        expect.anything(),
      );
    });

    it('should mark the caption as failed once retries run out', async () => {
      stateService.fetch.mockReturnValue({
        ...mockState,
        status: { chunking: StateActionStatus.COMPLETE },
      } as any);
      service.waiting = [job(mockStateId, mockFrameIds, { attempts: 3 })];
      vlmService.imageInference.mockRejectedValue(new Error('Test error'));

      service.checkProcessing();
      await flush();

      expect(service.waiting).toHaveLength(0);
      expect(stateService.updateFrameSummary).toHaveBeenCalledWith(
        mockStateId,
        mockQueueKey,
        StateActionStatus.ERROR,
      );
      // The summary still runs on the captions that did succeed.
      expect(eventEmitter.emit).toHaveBeenCalledWith(
        PipelineEvents.SUMMARY_TRIGGER,
        { stateId: mockStateId },
      );
    });

    it('should ignore the result of a caption whose summary was removed', async () => {
      let resolve!: (caption: string) => void;
      vlmService.imageInference.mockReturnValue(
        new Promise((res) => (resolve = res)),
      );
      service.waiting = [job(mockStateId, mockFrameIds)];

      service.checkProcessing();
      service.removeChunking(mockStateId);
      resolve('late caption');
      await flush();

      expect(eventEmitter.emit).not.toHaveBeenCalledWith(
        PipelineEvents.FRAME_CAPTION_COMPLETE,
        expect.anything(),
      );
    });

    describe('video input', () => {
      const videoState = {
        ...mockState,
        systemConfig: { ...mockState.systemConfig, vlmInput: 'video' },
      };
      const rejected = (status: number, message: string) =>
        Object.assign(new Error(`${status} ${message}`), { status });

      beforeEach(() => {
        stateService.fetch.mockReturnValue(videoState as any);
      });

      it('sends the window as one video request', () => {
        vlmService.videoInference.mockReturnValue(new Promise(() => {}));
        service.waiting = [job(mockStateId, mockFrameIds)];

        service.checkProcessing();

        expect(vlmService.videoInference).toHaveBeenCalledWith(
          expect.any(String),
          mockFrameIds.map(() => 'http://example.com/image.jpg'),
        );
        expect(vlmService.imageInference).not.toHaveBeenCalled();
      });

      it('fails the summary at once with the VLM error when it rejects the input', async () => {
        vlmService.videoInference.mockRejectedValue(
          rejected(400, 'Requested video FPS exceeds maximum decoded frame count'),
        );
        service.waiting = [job(mockStateId, mockFrameIds)];

        service.checkProcessing();
        await flush();

        expect(service.waiting).toHaveLength(0);
        expect(service.processing).toHaveLength(0);
        expect(stateService.updateFrameSummary).toHaveBeenCalledWith(
          mockStateId,
          mockQueueKey,
          StateActionStatus.ERROR,
        );
        expect(eventEmitter.emit).toHaveBeenCalledWith(
          PipelineEvents.CHUNKING_FAILED,
          {
            stateId: mockStateId,
            reason:
              'VLM video inference failed (HTTP 400): Requested video FPS exceeds maximum decoded frame count',
            upstreamStatus: 400,
          },
        );
      });

      it('retries server errors', async () => {
        vlmService.videoInference.mockRejectedValue(rejected(503, 'busy'));
        service.waiting = [job(mockStateId, mockFrameIds)];

        service.checkProcessing();
        await flush();

        expect(service.waiting[0]?.attempts).toBe(1);
        expect(eventEmitter.emit).not.toHaveBeenCalledWith(
          PipelineEvents.CHUNKING_FAILED,
          expect.anything(),
        );
      });

      it('fails the summary instead of skipping the chunk once retries run out', async () => {
        vlmService.videoInference.mockRejectedValue(rejected(500, 'boom'));
        service.waiting = [job(mockStateId, mockFrameIds, { attempts: 3 })];

        service.checkProcessing();
        await flush();

        expect(eventEmitter.emit).toHaveBeenCalledWith(
          PipelineEvents.CHUNKING_FAILED,
          expect.objectContaining({ stateId: mockStateId, upstreamStatus: 500 }),
        );
        expect(eventEmitter.emit).not.toHaveBeenCalledWith(
          PipelineEvents.SUMMARY_TRIGGER,
          expect.anything(),
        );
      });
    });
  });

  describe('ingestionFailed', () => {
    it('drops every job of the failed state', () => {
      service.waiting = [job(mockStateId, ['1']), job('other', ['1'])];
      service.processing = [job(mockStateId, ['2'])];

      service.ingestionFailed({ stateId: mockStateId, reason: 'boom' });

      expect(service.waiting.map((el) => el.stateId)).toEqual(['other']);
      expect(service.processing).toHaveLength(0);
    });
  });

  describe('hasProcessing', () => {
    beforeEach(() => {
      service.waiting = [];
      service.processing = [];
    });

    it('should return false when no items for the given stateId', () => {
      expect(service.hasProcessing(mockStateId)).toBe(false);
    });

    it('should return true when stateId is in waiting queue', () => {
      service.waiting = [job(mockStateId, mockFrameIds)];
      expect(service.hasProcessing(mockStateId)).toBe(true);
    });

    it('should return true when stateId is in processing queue', () => {
      service.processing = [job(mockStateId, mockFrameIds)];
      expect(service.hasProcessing(mockStateId)).toBe(true);
    });
  });

  describe('frameCaptionComplete', () => {
    const withChunking = (chunking: StateActionStatus) =>
      stateService.fetch.mockReturnValue({ status: { chunking } } as any);

    beforeEach(() => {
      service.processing = [];
      withChunking(StateActionStatus.COMPLETE);
    });

    it('should remove the frame from processing queue when completed', () => {
      service.processing = [
        job(mockStateId, mockFrameIds),
        job('other-state', ['5']),
      ];

      service.frameCaptionComplete({
        stateId: mockStateId,
        frameIds: mockFrameIds,
        caption: 'Test caption',
      });

      expect(service.processing).toHaveLength(1);
      expect(service.processing[0].stateId).toBe('other-state');
    });

    it('should emit SUMMARY_TRIGGER when ingestion is done and nothing is pending', () => {
      service.processing = [job(mockStateId, mockFrameIds)];

      service.frameCaptionComplete({
        stateId: mockStateId,
        frameIds: mockFrameIds,
        caption: 'Test caption',
      });

      expect(eventEmitter.emit).toHaveBeenCalledWith(
        PipelineEvents.SUMMARY_TRIGGER,
        { stateId: mockStateId },
      );
    });

    it('should not emit SUMMARY_TRIGGER while ingestion is still producing frames', () => {
      withChunking(StateActionStatus.IN_PROGRESS);
      service.processing = [job(mockStateId, mockFrameIds)];

      service.frameCaptionComplete({
        stateId: mockStateId,
        frameIds: mockFrameIds,
        caption: 'Test caption',
      });

      expect(eventEmitter.emit).not.toHaveBeenCalledWith(
        PipelineEvents.SUMMARY_TRIGGER,
        expect.anything(),
      );
    });

    it('should not emit SUMMARY_TRIGGER when processing for a stateId is still pending', () => {
      service.processing = [
        job(mockStateId, mockFrameIds),
        job(mockStateId, ['4']),
      ];

      service.frameCaptionComplete({
        stateId: mockStateId,
        frameIds: mockFrameIds,
        caption: 'Test caption',
      });

      expect(eventEmitter.emit).not.toHaveBeenCalledWith(
        PipelineEvents.SUMMARY_TRIGGER,
        expect.anything(),
      );
    });
  });

  describe('createChunkSearchEmbeddings', () => {
    const chunkState = {
      userInputs: { chunkDuration: 8 },
      frames: { '2': { chunkId: '1' } },
      video: { videoId: 'video-1', tags: ['lobby'] },
    };

    it('records textEmbeddings on the video once a chunk caption is embedded', () => {
      stateService.fetch.mockReturnValue(chunkState as any);

      service.createChunkSearchEmbeddings({
        stateId: mockStateId,
        frameIds: mockFrameIds,
        caption: 'A person walks in',
      });

      expect(dataPrepShimService.createEmbeddingsFromSummary).toHaveBeenCalledWith(
        expect.objectContaining({
          video_id: 'video-1',
          video_start_time: 0,
          video_end_time: 8,
        }),
      );
      expect(stateService.searchEmbeddingsCreated).toHaveBeenCalledWith(
        mockStateId,
        mockQueueKey,
      );
      expect(eventEmitter.emit).toHaveBeenCalledWith(
        VideoEvents.EMBEDDINGS_STATUS,
        { videoId: 'video-1', kind: 'textEmbeddings', created: true },
      );
    });

    it('points later chunks at their own start time', () => {
      stateService.fetch.mockReturnValue({
        ...chunkState,
        frames: { '2': { chunkId: '3' } },
      } as any);

      service.createChunkSearchEmbeddings({
        stateId: mockStateId,
        frameIds: mockFrameIds,
        caption: 'A tram passes',
      });

      expect(dataPrepShimService.createEmbeddingsFromSummary).toHaveBeenCalledWith(
        expect.objectContaining({ video_start_time: 16, video_end_time: 24 }),
      );
    });

    it('does not report a status when the chunk embedding fails', () => {
      stateService.fetch.mockReturnValue(chunkState as any);
      dataPrepShimService.createEmbeddingsFromSummary.mockReturnValue(
        throwError(() => new Error('dataprep down')) as any,
      );

      service.createChunkSearchEmbeddings({
        stateId: mockStateId,
        frameIds: mockFrameIds,
        caption: 'A person walks in',
      });

      expect(eventEmitter.emit).not.toHaveBeenCalledWith(
        VideoEvents.EMBEDDINGS_STATUS,
        expect.anything(),
      );
    });
  });

  describe('caption completion', () => {
    const complete = () =>
      service['inferenceCompleteHandler']('A caption', mockStateId, [
        { frameData: { frameId: '1' } as any, query: '', imageUrl: '' },
      ]);

    it.each([
      [true, 'unified'],
      [false, 'dual'],
    ])(
      'requests chunk-caption embeddings only when captions are indexed (%s, %s mode)',
      (embeds) => {
        featuresService.embedsChunkCaptions.mockReturnValue(embeds);

        complete();

        const requested = eventEmitter.emit.mock.calls.some(
          ([event]) => event === PipelineEvents.CHUNK_SEARCH_EMBEDDINGS,
        );
        expect(requested).toBe(embeds);
        expect(eventEmitter.emit).toHaveBeenCalledWith(
          PipelineEvents.FRAME_CAPTION_COMPLETE,
          expect.objectContaining({
            stateId: mockStateId,
            caption: 'A caption',
          }),
        );
      },
    );
  });
});
