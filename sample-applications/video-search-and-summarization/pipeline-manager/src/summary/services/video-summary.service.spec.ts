// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import {
  BadRequestException,
  HttpException,
  NotFoundException,
  ServiceUnavailableException,
} from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { Test } from '@nestjs/testing';
import { mkdtemp, rm, stat, writeFile } from 'fs/promises';
import { tmpdir } from 'os';
import { join } from 'path';
import { EVAMPipelines } from 'src/evam/models/evam.model';
import { StateActionStatus } from 'src/state-manager/models/state.model';
import { StateService } from 'src/state-manager/services/state.service';
import { VlmInputMode } from 'src/video-upload/models/upload.model';
import { AppConfigService } from 'src/video-upload/services/app-config.service';
import { VideoValidatorService } from 'src/video-upload/services/video-validator.service';
import { VideoService } from 'src/video-upload/services/video.service';
import { VideoSummaryService } from './video-summary.service';

describe('VideoSummaryService', () => {
  let service: VideoSummaryService;
  let video: { getVideo: jest.Mock; uploadVideo: jest.Mock };
  let state: { create: jest.Mock; fetch: jest.Mock };
  let appConfig: { systemConfig: jest.Mock; systemConfigWithMeta: jest.Mock };
  let validator: { isStreamable: jest.Mock; resolveSafeUploadPath: jest.Mock };

  const storedVideo = { videoId: 'vid-1', name: 'clip.mp4' };

  beforeEach(async () => {
    video = {
      getVideo: jest.fn().mockResolvedValue(storedVideo),
      uploadVideo: jest.fn().mockResolvedValue('vid-1'),
    };
    state = {
      create: jest
        .fn()
        .mockImplementation((v, title, systemConfig, userInputs) =>
          Promise.resolve({
            stateId: 'state-1',
            video: v,
            title,
            systemConfig,
            userInputs,
          }),
        ),
      fetch: jest.fn(),
    };
    appConfig = {
      systemConfig: jest.fn().mockReturnValue({
        multiFrame: 12,
        frameOverlap: 2,
        evamPipeline: EVAMPipelines.OBJECT_DETECTION,
        framePrompt: 'saved frame prompt',
        produceFinalSummary: false,
      }),
      systemConfigWithMeta: jest.fn().mockResolvedValue({
        meta: {
          audioModels: [{ model_id: 'tiny' }, { model_id: 'small' }],
          defaultAudioModel: 'small',
        },
      }),
    };
    validator = {
      isStreamable: jest.fn().mockResolvedValue(true),
      resolveSafeUploadPath: jest.fn((p: string) => p),
    };

    const module = await Test.createTestingModule({
      providers: [
        VideoSummaryService,
        { provide: VideoService, useValue: video },
        { provide: StateService, useValue: state },
        { provide: AppConfigService, useValue: appConfig },
        { provide: VideoValidatorService, useValue: validator },
        {
          provide: ConfigService,
          useValue: { get: jest.fn().mockReturnValue(32) },
        },
      ],
    }).compile();

    service = module.get(VideoSummaryService);
  });

  describe('parseOptions', () => {
    it('parses multipart strings and applies defaults', () => {
      expect(
        service.parseOptions({
          chunkDuration: '10',
          samplingFrame: '8',
          includeAudio: 'false',
        }),
      ).toEqual(
        expect.objectContaining({
          chunkDuration: 10,
          samplingFrame: 8,
          frameWidth: 480,
          evamPipeline: EVAMPipelines.BASIC_INGESTION,
          includeAudio: false,
        }),
      );
    });

    it.each([
      [{ chunkDuration: '1' }, 'chunkDuration'],
      [{ chunkDuration: '2.5' }, 'chunkDuration'],
      [{ samplingFrame: '33' }, 'samplingFrame'],
      [{ frameWidth: 'wide' }, 'frameWidth'],
      [{ includeAudio: 'yes' }, 'includeAudio'],
      [{ evamPipeline: 'other' }, 'evamPipeline'],
      [{ evamPipeline: 5 }, 'evamPipeline must be text'],
      [{ framePrompt: 5 }, 'framePrompt must be text'],
      [{ summarySinglePrompt: 'a'.repeat(20001) }, 'at most 20000'],
      [{ title: { a: 1 } }, 'title must be text'],
      [{ audioModel: ['x'] }, 'audioModel must be text'],
      [{ tags: ['a', 1] }, 'tags must be'],
      [
        { summaryMapPrompt: 'Condense these.' },
        'summaryMapPrompt must contain the %data%',
      ],
    ])('rejects %j', (body, field) => {
      expect(() => service.parseOptions(body as any)).toThrow(
        new RegExp(field),
      );
    });

    it('accepts summary prompts that contain %data%', () => {
      expect(
        service.parseOptions({ summaryReducePrompt: 'Merge:\n%data%' })
          .summaryReducePrompt,
      ).toBe('Merge:\n%data%');
    });

    it('accepts tags as one comma-separated string or a repeated field', () => {
      expect(service.parseOptions({ tags: 'a, b,,a' }).tags).toEqual([
        'a',
        'b',
      ]);
      expect(service.parseOptions({ tags: ['a', 'b,c'] }).tags).toEqual([
        'a',
        'b',
        'c',
      ]);
    });
  });

  describe('start', () => {
    let dir: string;
    let filePath: string;
    const file = () =>
      ({
        path: filePath,
        originalname: 'upload.mp4',
        filename: 'abc',
      }) as Express.Multer.File;

    beforeEach(async () => {
      dir = await mkdtemp(join(tmpdir(), 'video-summary-'));
      filePath = join(dir, 'upload');
      await writeFile(filePath, 'data');
    });

    afterEach(() => rm(dir, { recursive: true, force: true }));

    const exists = () =>
      stat(filePath).then(
        () => true,
        () => false,
      );

    it('creates a video-input state for an uploaded file', async () => {
      await service.start(file(), {
        tags: 'a, b,',
        chunkDuration: '10',
        samplingFrame: '8',
      });

      expect(video.uploadVideo).toHaveBeenCalledWith(filePath, 'upload.mp4', {
        name: 'upload.mp4',
        tagsArray: ['a', 'b'],
      });
      const [, title, systemConfig, userInputs] = state.create.mock.calls[0];
      expect(title).toBe('clip.mp4');
      expect(systemConfig).toEqual(
        expect.objectContaining({
          vlmInput: VlmInputMode.VIDEO,
          frameOverlap: 0,
          multiFrame: 8,
          evamPipeline: EVAMPipelines.BASIC_INGESTION,
          produceFinalSummary: true,
          audioModel: 'small',
          framePrompt: 'saved frame prompt',
        }),
      );
      expect(userInputs).toEqual({
        chunkDuration: 10,
        samplingFrame: 8,
        frameOverlap: 0,
        multiFrame: 8,
        frameWidth: 480,
      });
    });

    it('requires exactly one of a file or videoId', async () => {
      await expect(service.start(undefined, {})).rejects.toThrow(
        BadRequestException,
      );
      await expect(service.start(file(), { videoId: 'vid-1' })).rejects.toThrow(
        BadRequestException,
      );
      expect(await exists()).toBe(false);
    });

    it('rejects a videoId that is not text', async () => {
      await expect(
        service.start(undefined, { videoId: 123 } as any),
      ).rejects.toThrow('videoId must be text');
    });

    it('removes the received file when validation fails', async () => {
      await expect(
        service.start(file(), { frameWidth: '9000' }),
      ).rejects.toThrow(BadRequestException);
      expect(await exists()).toBe(false);
      expect(video.uploadVideo).not.toHaveBeenCalled();
    });

    it('returns 503 when audio is requested but unavailable', async () => {
      appConfig.systemConfigWithMeta.mockResolvedValue({
        meta: { audioModels: [] },
      });

      await expect(
        service.start(undefined, { videoId: 'vid-1' }),
      ).rejects.toThrow(ServiceUnavailableException);
    });

    it('summarizes without audio when includeAudio is false', async () => {
      await service.start(undefined, { videoId: 'vid-1', includeAudio: false });

      expect(appConfig.systemConfigWithMeta).not.toHaveBeenCalled();
      expect(state.create.mock.calls[0][2].audioModel).toBeUndefined();
    });

    it('returns 404 for an unknown videoId', async () => {
      video.getVideo.mockResolvedValue(null);

      await expect(
        service.start(undefined, { videoId: 'missing', includeAudio: false }),
      ).rejects.toThrow(NotFoundException);
    });
  });

  describe('waitForResult', () => {
    const baseState = {
      stateId: 'state-1',
      video: storedVideo,
      userInputs: { chunkDuration: 10 },
      frames: { '1': { chunkId: '1' }, '9': { chunkId: '2' } },
      lastError: null as string | null,
    };

    it('returns the summary and chunk descriptions in time order', async () => {
      state.fetch.mockReturnValue({
        ...baseState,
        summary: 'final',
        status: {
          summarizing: StateActionStatus.COMPLETE,
          chunking: StateActionStatus.COMPLETE,
        },
        frameSummaries: {
          b: {
            startFrame: '9',
            summary: 'second',
            status: StateActionStatus.COMPLETE,
          },
          a: {
            startFrame: '1',
            summary: 'first',
            status: StateActionStatus.COMPLETE,
          },
        },
      });

      await expect(service.waitForResult('state-1', 5)).resolves.toEqual({
        summaryPipelineId: 'state-1',
        videoId: 'vid-1',
        status: 'complete',
        summary: 'final',
        segments: [
          { startSeconds: 0, endSeconds: 10, summary: 'first' },
          { startSeconds: 10, endSeconds: 20, summary: 'second' },
        ],
      });
    });

    it('passes a VLM rejection through with its status', async () => {
      const failed = {
        ...baseState,
        lastError: 'VLM video inference failed (HTTP 400): too many frames',
        frameSummaries: {},
        status: {
          summarizing: StateActionStatus.NA,
          chunking: StateActionStatus.IN_PROGRESS,
        },
      };
      state.fetch.mockImplementation(() => failed);

      const pending = service.waitForResult('state-1', 5);
      service.chunkingFailed({
        stateId: 'state-1',
        reason: failed.lastError,
        upstreamStatus: 400,
      });
      failed.status.chunking = StateActionStatus.ERROR;

      const error: HttpException = await pending.catch((e) => e);
      expect(error.getStatus()).toBe(400);
      expect(error.getResponse()).toEqual(
        expect.objectContaining({
          message: failed.lastError,
          summaryPipelineId: 'state-1',
          upstreamStatus: 400,
        }),
      );
    });

    it('reports other failures as 502', async () => {
      state.fetch.mockReturnValue({
        ...baseState,
        lastError: 'LLM unavailable',
        frameSummaries: {},
        status: {
          summarizing: StateActionStatus.ERROR,
          chunking: StateActionStatus.COMPLETE,
        },
      });

      const error: HttpException = await service
        .waitForResult('state-1', 5)
        .catch((e) => e);
      expect(error.getStatus()).toBe(502);
    });

    it('returns inProgress when the timeout passes', async () => {
      jest.useFakeTimers();
      try {
        state.fetch.mockReturnValue({
          ...baseState,
          frameSummaries: {},
          status: {
            summarizing: StateActionStatus.NA,
            chunking: StateActionStatus.IN_PROGRESS,
          },
        });

        const pending = service.waitForResult('state-1', 1);
        await jest.advanceTimersByTimeAsync(1500);

        await expect(pending).resolves.toEqual(
          expect.objectContaining({ status: 'inProgress' }),
        );
      } finally {
        jest.useRealTimers();
      }
    });

    it('ignores failures of states nobody is waiting for', () => {
      service.chunkingFailed({
        stateId: 'other',
        reason: 'x',
        upstreamStatus: 400,
      });
      expect((service as any).upstreamStatus.size).toBe(0);
    });
  });
});
