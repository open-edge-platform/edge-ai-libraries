// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { HttpException } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { Test } from '@nestjs/testing';
import { DatastoreService } from 'src/datastore/services/datastore.service';
import { TemplateService } from 'src/language-model/services/template.service';
import { VlmService } from 'src/language-model/services/vlm.service';
import { StateActionStatus } from 'src/state-manager/models/state.model';
import { StateService } from 'src/state-manager/services/state.service';
import { VlmInputMode } from 'src/video-upload/models/upload.model';
import { SummaryVerifyDTO, VerifyMode } from '../models/summary-verify.model';
import { SummaryVerifyService } from './summary-verify.service';

/** A 3-chunk, 10 s per chunk summary with 2 frames per chunk. */
function makeState(overrides: Record<string, unknown> = {}) {
  const frames: Record<string, unknown> = {};
  const frameSummaries: Record<string, unknown> = {};
  for (let chunk = 1; chunk <= 3; chunk++) {
    const ids = [`${chunk * 2 - 1}`, `${chunk * 2}`];
    for (const id of ids) {
      frames[id] = {
        frameId: id,
        chunkId: `${chunk}`,
        frameUri: `/bucket/s1/frame/chunk_${chunk}_frame_${id}.jpeg`,
        metadata:
          chunk === 1
            ? { objects: [{ detection: { label: 'dog' } }] }
            : undefined,
      };
    }
    frameSummaries[ids.join('#')] = {
      frames: ids,
      frameKey: ids.join('#'),
      startFrame: ids[0],
      endFrame: ids[1],
      summary: `caption ${chunk}`,
      status: StateActionStatus.COMPLETE,
    };
  }
  return {
    stateId: 's1',
    video: { videoId: 'v1' },
    systemConfig: { framePrompt: 'Describe.', vlmInput: VlmInputMode.IMAGES },
    userInputs: { chunkDuration: 10, samplingFrame: 2 },
    frames,
    frameSummaries,
    audio: {
      transcript: [
        {
          id: '1',
          startTime: '00:00:12,000',
          endTime: '00:00:14,000',
          startSeconds: 12,
          endSeconds: 14,
          text: 'hello',
        },
      ],
    },
    ...overrides,
  };
}

describe('SummaryVerifyService', () => {
  let service: SummaryVerifyService;
  let state: { fetch: jest.Mock };
  let vlm: {
    videoInference: jest.Mock;
    imageInference: jest.Mock;
    getInferenceConfig: jest.Mock;
  };

  beforeEach(async () => {
    state = { fetch: jest.fn().mockReturnValue(makeState()) };
    vlm = {
      videoInference: jest.fn().mockResolvedValue('new video caption'),
      imageInference: jest.fn().mockResolvedValue('new image caption'),
      getInferenceConfig: jest.fn().mockReturnValue({ model: 'vlm-1' }),
    };
    const module = await Test.createTestingModule({
      providers: [
        SummaryVerifyService,
        TemplateService,
        { provide: StateService, useValue: state },
        { provide: VlmService, useValue: vlm },
        {
          provide: DatastoreService,
          useValue: { getWithURL: (path: string) => `http://minio${path}` },
        },
        { provide: ConfigService, useValue: { get: () => 32 } },
      ],
    }).compile();
    service = module.get(SummaryVerifyService);
  });

  it('re-captions the segments in range from their stored frames as video', async () => {
    const result = await service.verify('s1', {
      startSeconds: 10,
      endSeconds: 15,
    });

    expect(result).toEqual({
      summaryPipelineId: 's1',
      videoId: 'v1',
      mode: VerifyMode.VIDEO,
      originalMode: VerifyMode.IMAGE,
      model: 'vlm-1',
      segments: [
        expect.objectContaining({
          startSeconds: 10,
          endSeconds: 20,
          frameCount: 2,
          originalSummary: 'caption 2',
          verificationSummary: 'new video caption',
        }),
      ],
    });
    const [prompt, urls] = vlm.videoInference.mock.calls[0];
    expect(urls).toEqual([
      'http://minio/bucket/s1/frame/chunk_2_frame_3.jpeg',
      'http://minio/bucket/s1/frame/chunk_2_frame_4.jpeg',
    ]);
    expect(prompt).toContain('Describe.');
    expect(prompt).toContain('hello');
    expect(prompt).not.toContain('dog');
  });

  it('adds detected objects, and honours mode, prompt and transcript options', async () => {
    const result = await service.verify('s1', {
      endSeconds: '5',
      mode: 'image',
      framePrompt: 'Count dogs.',
      includeTranscript: 'false',
    });

    expect(result.segments).toHaveLength(1);
    expect(vlm.videoInference).not.toHaveBeenCalled();
    const [prompt] = vlm.imageInference.mock.calls[0];
    expect(prompt).toContain('Count dogs.');
    expect(prompt).toContain('dog');
    expect(prompt).not.toContain('hello');
  });

  it('verifies every segment when no range is given', async () => {
    const result = await service.verify('s1', undefined);
    expect(result.segments.map((el) => el.originalSummary)).toEqual([
      'caption 1',
      'caption 2',
      'caption 3',
    ]);
  });

  it.each([
    [{ startSeconds: 10, endSeconds: 20 }, ['caption 2']],
    [{ startSeconds: 9.5, endSeconds: 10.5 }, ['caption 1', 'caption 2']],
    [{ startSeconds: 10, endSeconds: 10 }, ['caption 2']],
    [{ startSeconds: 30, endSeconds: 30 }, null],
  ])(
    'selects only segments that overlap %j, not ones touching an edge',
    async (body, captions) => {
      const run = service.verify('s1', body);
      if (!captions) {
        await expect(run).rejects.toThrow('No captioned segment');
        return;
      }
      const result = await run;
      expect(result.segments.map((el) => el.originalSummary)).toEqual(captions);
    },
  );

  it.each([
    [{ startSeconds: -1 }, 400, 'startSeconds must be a number'],
    [[1, 2], 400, 'Body must be a JSON object'],
    ['start', 400, 'Body must be a JSON object'],
    [{ endSeconds: 'soon' }, 400, 'endSeconds must be a number'],
    [{ startSeconds: 20, endSeconds: 10 }, 400, 'greater than or equal'],
    [{ mode: 'audio' }, 400, 'Unknown mode'],
    [{ framePrompt: 5 }, 400, 'framePrompt must be text'],
    [{ includeTranscript: 'maybe' }, 400, 'includeTranscript'],
    [{ startSeconds: 100 }, 404, 'No captioned segment between 100 s'],
  ])('rejects %j with %i', async (body, status, message) => {
    const error = await service
      .verify('s1', body as SummaryVerifyDTO)
      .catch((e) => e);
    expect(error).toBeInstanceOf(HttpException);
    expect((error as HttpException).getStatus()).toBe(status);
    expect((error as HttpException).message).toContain(message);
  });

  it('returns 404 for an unknown summary or one with no captions yet', async () => {
    state.fetch.mockReturnValueOnce(undefined);
    await expect(service.verify('nope', {})).rejects.toThrow(
      'Summary not found',
    );
    state.fetch.mockReturnValueOnce(makeState({ frameSummaries: {} }));
    await expect(service.verify('s1', {})).rejects.toThrow(
      'no captioned segments',
    );
  });

  it('caps the segments per request', () => {
    const many = makeState();
    for (let i = 0; i < 10; i++) {
      (many.frameSummaries as Record<string, unknown>)[`x${i}`] = {
        ...(many.frameSummaries as Record<string, any>)['1#2'],
      };
    }
    expect(() =>
      service.selectSegments(many as any, service.parseOptions({})),
    ).toThrow('verify at most 10');
  });

  it('rejects video mode when a segment has more frames than the video limit', async () => {
    const big = makeState();
    const caption = (big.frameSummaries as Record<string, any>)['1#2'];
    caption.frames = Array.from({ length: 33 }, () => '1');
    await expect(
      service.verify('s1', { endSeconds: 5 }).then(() => null),
    ).resolves.toBeNull();
    state.fetch.mockReturnValueOnce(big);
    await expect(service.verify('s1', { endSeconds: 5 })).rejects.toThrow(
      'video mode sends at most 32',
    );
  });

  it('passes VLM client errors through with their status', async () => {
    vlm.videoInference.mockRejectedValueOnce(
      Object.assign(new Error('400 Invalid number of frames'), { status: 400 }),
    );
    const error = (await service
      .verify('s1', { endSeconds: 5 })
      .catch((e) => e)) as HttpException;
    expect(error.getStatus()).toBe(400);
    expect(error.getResponse()).toEqual(
      expect.objectContaining({
        upstreamStatus: 400,
        message:
          'VLM video inference failed (HTTP 400) for the segment at 0-10 s: Invalid number of frames',
      }),
    );
  });

  it('maps VLM outages and empty captions to 502', async () => {
    vlm.videoInference.mockRejectedValueOnce(new Error('connect ECONNREFUSED'));
    let error = (await service
      .verify('s1', { endSeconds: 5 })
      .catch((e) => e)) as HttpException;
    expect(error.getStatus()).toBe(502);
    expect(error.message).toContain('ECONNREFUSED');

    vlm.videoInference.mockResolvedValueOnce('  ');
    error = (await service
      .verify('s1', { endSeconds: 5 })
      .catch((e) => e)) as HttpException;
    expect(error.getStatus()).toBe(502);
    expect(error.message).toContain('empty caption');
  });
});
