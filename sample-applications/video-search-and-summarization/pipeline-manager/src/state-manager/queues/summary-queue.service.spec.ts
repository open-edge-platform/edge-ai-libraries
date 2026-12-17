// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Test, TestingModule } from '@nestjs/testing';
import { SummaryQueueService } from './summary-queue.service';
import { StateService } from '../services/state.service';
import { LlmService } from 'src/language-model/services/llm.service';
import { EventEmitter2 } from '@nestjs/event-emitter';
import { ConfigService } from '@nestjs/config';
import { PipelineEvents } from 'src/events/Pipeline.events';
import { Subject } from 'rxjs';
import { TemplateService } from 'src/language-model/services/template.service';
import { InferenceCountService } from 'src/language-model/services/inference-count.service';
import { StateActionStatus } from '../models/state.model';

describe('SummaryQueueService', () => {
  let service: SummaryQueueService;
  let states: Record<string, any>;
  let stateService: Record<string, jest.Mock>;
  let llmService: {
    summarizeMapReduce: jest.Mock;
    getInferenceConfig: jest.Mock;
  };
  let eventEmitter: { emit: jest.Mock };
  let inferenceCount: Record<string, jest.Mock>;
  let llmSlots: number;
  let llmInUse: number;

  const flush = async () => {
    for (let i = 0; i < 5; i++) {
      await new Promise((resolve) => setImmediate(resolve));
    }
  };

  const caption = (
    startFrame: string,
    summary: string,
    status = StateActionStatus.COMPLETE,
  ) => ({
    startFrame,
    summary,
    status,
  });

  const makeState = (
    stateId: string,
    createdAt: string,
    extra: Record<string, any> = {},
  ) => ({
    stateId,
    createdAt,
    status: {
      chunking: StateActionStatus.COMPLETE,
      summarizing: StateActionStatus.READY,
    },
    frameSummaries: {
      b: caption('5', 'Second caption'),
      a: caption('1', 'First caption'),
      c: caption('9', 'Failed caption', StateActionStatus.ERROR),
      d: caption('12', '   '),
    },
    systemConfig: {
      summaryMapPrompt: 'Map %audio_summary%',
      summaryReducePrompt: 'Reduce prompt',
      summarySinglePrompt: 'Single prompt',
    },
    audio: undefined as any,
    ...extra,
  });

  const streams = (text: string) =>
    jest.fn(
      async (_texts, _map, _reduce, _single, streamer: Subject<string>) => {
        streamer.next(text);
        streamer.complete();
      },
    );

  beforeEach(async () => {
    states = {};
    llmSlots = 1;
    llmInUse = 0;

    stateService = {
      fetch: jest.fn((id: string) => states[id]),
      exists: jest.fn((id: string) => Boolean(states[id])),
      addTextInferenceConfig: jest.fn(),
      updateSummaryStatus: jest.fn(),
      resetSummary: jest.fn(),
      setSummaryError: jest.fn(),
      audioTranscriptSummaryProcessing: jest.fn(),
      audioTranscriptSummaryComplete: jest.fn(),
      audioTranscriptSummaryError: jest.fn(),
    };

    llmService = {
      summarizeMapReduce: streams('A summary'),
      getInferenceConfig: jest.fn().mockReturnValue({ model: 'test-model' }),
    };

    eventEmitter = { emit: jest.fn() };

    inferenceCount = {
      tryAcquireLlm: jest.fn(() => {
        if (llmInUse >= llmSlots) return false;
        llmInUse++;
        return true;
      }),
      releaseLlm: jest.fn(() => {
        llmInUse--;
      }),
      setPendingLlmOrder: jest.fn(),
    };

    const module: TestingModule = await Test.createTestingModule({
      providers: [
        SummaryQueueService,
        { provide: StateService, useValue: stateService },
        { provide: LlmService, useValue: llmService },
        { provide: EventEmitter2, useValue: eventEmitter },
        {
          provide: ConfigService,
          useValue: {
            get: jest.fn((key: string) => {
              if (key === 'openai.usecase') return 'default';
              if (key === 'pipeline.inferenceMaxRetries') return 1;
              return null;
            }),
          },
        },
        { provide: InferenceCountService, useValue: inferenceCount },
        {
          provide: TemplateService,
          useValue: { getTemplate: jest.fn().mockReturnValue('') },
        },
      ],
    }).compile();

    service = module.get(SummaryQueueService);
    // Dispatch is driven explicitly by the tests.
    jest.spyOn(service as any, 'scheduleDispatch').mockImplementation();
  });

  const emitted = (event: string) =>
    eventEmitter.emit.mock.calls
      .filter(([name]) => name === event)
      .map(([, payload]) => payload);

  describe('streamTrigger', () => {
    beforeEach(() => {
      states.s1 = makeState('s1', '2026-01-01T00:00:00.000Z');
    });

    it('queues a video summary once', () => {
      service.streamTrigger({ stateId: 's1' });
      service.streamTrigger({ stateId: 's1' });

      expect(service.waiting).toEqual([
        expect.objectContaining({
          stateId: 's1',
          taskType: 'videoSummary',
          order: Date.parse('2026-01-01T00:00:00.000Z'),
          attempts: 0,
        }),
      ]);
    });

    it.each([
      StateActionStatus.IN_PROGRESS,
      StateActionStatus.COMPLETE,
      StateActionStatus.ERROR,
    ])('does not requeue a summary that is %s', (summarizing) => {
      states.s1.status.summarizing = summarizing;
      service.streamTrigger({ stateId: 's1' });
      expect(service.waiting).toHaveLength(0);
    });

    it('marks the summary NA when produceFinalSummary is false', () => {
      states.s1.systemConfig.produceFinalSummary = false;

      service.streamTrigger({ stateId: 's1' });

      expect(service.waiting).toHaveLength(0);
      expect(stateService.updateSummaryStatus).toHaveBeenCalledWith(
        's1',
        StateActionStatus.NA,
      );
    });

    it('ignores unknown states', () => {
      service.streamTrigger({ stateId: 'missing' });
      expect(service.waiting).toHaveLength(0);
    });
  });

  describe('processQueue', () => {
    it('summarizes only completed, non-empty captions in frame order', async () => {
      states.s1 = makeState('s1', '2026-01-01T00:00:00.000Z');
      service.streamTrigger({ stateId: 's1' });

      service.processQueue();
      await flush();

      expect(stateService.resetSummary).toHaveBeenCalledWith('s1');
      expect(llmService.summarizeMapReduce).toHaveBeenCalledWith(
        ['First caption', 'Second caption'],
        'Map ',
        'Reduce prompt',
        'Single prompt',
        expect.any(Subject),
        expect.objectContaining({
          tryAcquire: expect.any(Function),
          release: expect.any(Function),
        }),
      );
      expect(emitted(PipelineEvents.SUMMARY_STREAM)).toEqual([
        { stateId: 's1', streamChunk: 'A summary' },
      ]);
      expect(emitted(PipelineEvents.SUMMARY_COMPLETE)).toEqual([
        { stateId: 's1', summary: 'A summary' },
      ]);
      expect(service.processing).toHaveLength(0);
      expect(inferenceCount.releaseLlm).toHaveBeenCalledTimes(1);
      expect(llmInUse).toBe(0);
    });

    it('starts the oldest request first, whatever the trigger order', () => {
      states.newer = makeState('newer', '2026-01-02T00:00:00.000Z');
      states.older = makeState('older', '2026-01-01T00:00:00.000Z');
      llmService.summarizeMapReduce.mockReturnValue(new Promise(() => {}));

      service.streamTrigger({ stateId: 'newer' });
      service.streamTrigger({ stateId: 'older' });
      service.processQueue();

      expect(service.processing.map((el) => el.stateId)).toEqual(['older']);
      expect(service.waiting.map((el) => el.stateId)).toEqual(['newer']);
      expect(inferenceCount.setPendingLlmOrder).toHaveBeenLastCalledWith(
        Date.parse('2026-01-02T00:00:00.000Z'),
      );
    });

    it('fills every free LLM slot', () => {
      llmSlots = 2;
      states.s1 = makeState('s1', '2026-01-01T00:00:00.000Z');
      states.s2 = makeState('s2', '2026-01-02T00:00:00.000Z');
      llmService.summarizeMapReduce.mockReturnValue(new Promise(() => {}));

      service.streamTrigger({ stateId: 's1' });
      service.streamTrigger({ stateId: 's2' });
      service.processQueue();

      expect(service.processing).toHaveLength(2);
      expect(inferenceCount.setPendingLlmOrder).toHaveBeenLastCalledWith(null);
    });

    it('runs the audio summary before the video summary that depends on it', async () => {
      states.s1 = makeState('s1', '2026-01-01T00:00:00.000Z', {
        systemConfig: {
          summaryMapPrompt: 'Map %audio_summary%',
          summaryReducePrompt: 'R',
          summarySinglePrompt: 'S',
          audioModel: 'whisper',
          audioUseFullTranscriptSummary: true,
        },
        audio: {
          transcript: [
            { id: '1', startTime: 'a', endTime: 'b', text: 'Hello' },
          ],
          transcriptSummaryStatus: StateActionStatus.READY,
        },
      });
      llmService.summarizeMapReduce = streams('Audio summary');

      service.streamTrigger({ stateId: 's1' });
      service.audioSummaryTrigger({ stateId: 's1' });
      service.processQueue();

      expect(service.processing.map((el) => el.taskType)).toEqual([
        'audioTranscriptSummary',
      ]);
      await flush();

      expect(stateService.audioTranscriptSummaryComplete).toHaveBeenCalledWith(
        's1',
        'Audio summary',
      );
      expect(emitted(PipelineEvents.AUDIO_SUMMARY_COMPLETE)).toEqual([
        { stateId: 's1' },
      ]);

      // The video summary waits until the audio summary has settled.
      service.processQueue();
      expect(service.processing).toHaveLength(0);

      states.s1.audio.transcriptSummaryStatus = StateActionStatus.COMPLETE;
      states.s1.audio.transcriptSummary = 'Audio summary';
      service.processQueue();
      await flush();

      expect(llmService.summarizeMapReduce).toHaveBeenLastCalledWith(
        ['First caption', 'Second caption'],
        expect.stringContaining('Audio Transcript Summary:\nAudio summary'),
        'R',
        'S',
        expect.any(Subject),
        expect.anything(),
      );
    });

    it('does not start summaries for a state whose ingestion failed', () => {
      states.s1 = makeState('s1', '2026-01-01T00:00:00.000Z');
      service.streamTrigger({ stateId: 's1' });
      states.s1.status.chunking = StateActionStatus.ERROR;

      service.processQueue();

      expect(service.processing).toHaveLength(0);
      expect(inferenceCount.tryAcquireLlm).not.toHaveBeenCalled();
    });

    it('marks the summary failed when no caption succeeded', async () => {
      states.s1 = makeState('s1', '2026-01-01T00:00:00.000Z', {
        frameSummaries: { a: caption('1', 'x', StateActionStatus.ERROR) },
      });
      service.streamTrigger({ stateId: 's1' });

      service.processQueue();
      await flush();

      expect(llmService.summarizeMapReduce).not.toHaveBeenCalled();
      expect(stateService.setSummaryError).toHaveBeenCalledWith(
        's1',
        expect.stringContaining('No frame captions'),
      );
      expect(llmInUse).toBe(0);
    });
  });

  describe('failures', () => {
    beforeEach(() => {
      states.s1 = makeState('s1', '2026-01-01T00:00:00.000Z');
      service.streamTrigger({ stateId: 's1' });
    });

    it('retries a failed summary after a backoff, then marks it failed', async () => {
      llmService.summarizeMapReduce.mockRejectedValue(new Error('LLM down'));

      service.processQueue();
      await flush();

      expect(service.waiting).toEqual([
        expect.objectContaining({ stateId: 's1', attempts: 1 }),
      ]);
      expect(service.waiting[0].notBefore).toBeGreaterThan(Date.now());
      expect(stateService.updateSummaryStatus).toHaveBeenCalledWith(
        's1',
        StateActionStatus.READY,
      );
      expect(llmInUse).toBe(0);

      // Still backing off.
      service.processQueue();
      expect(service.processing).toHaveLength(0);

      service.waiting[0].notBefore = 0;
      service.processQueue();
      await flush();

      expect(service.waiting).toHaveLength(0);
      expect(stateService.setSummaryError).toHaveBeenCalledWith(
        's1',
        'Summary generation failed: LLM down',
      );
      expect(stateService.resetSummary).toHaveBeenCalledTimes(2);
      expect(llmInUse).toBe(0);
    });

    it('treats an empty summary as a failure', async () => {
      llmService.summarizeMapReduce = streams('  ');

      service.processQueue();
      await flush();

      expect(emitted(PipelineEvents.SUMMARY_COMPLETE)).toHaveLength(0);
      expect(service.waiting[0]?.attempts).toBe(1);
    });

    it('lets the video summary continue when the audio summary fails', async () => {
      states.s1.audio = {
        transcript: [{ id: '1', startTime: 'a', endTime: 'b', text: 'Hello' }],
      };
      service.waiting = [];
      service.audioSummaryTrigger({ stateId: 's1' });
      service.waiting[0].attempts = 1;
      llmService.summarizeMapReduce.mockRejectedValue(new Error('boom'));

      service.processQueue();
      await flush();

      expect(stateService.audioTranscriptSummaryError).toHaveBeenCalledWith(
        's1',
      );
      expect(emitted(PipelineEvents.AUDIO_SUMMARY_COMPLETE)).toEqual([
        { stateId: 's1' },
      ]);
    });

    it('discards the result of a summary that was removed mid-run', async () => {
      let finish!: () => void;
      llmService.summarizeMapReduce.mockImplementation(
        (_t, _m, _r, _s, streamer: Subject<string>) =>
          new Promise<void>((resolve) => {
            finish = () => {
              streamer.next('late');
              resolve();
            };
          }),
      );

      service.processQueue();
      service.removeSummary('s1');
      delete states.s1;
      finish();
      await flush();

      expect(emitted(PipelineEvents.SUMMARY_STREAM)).toHaveLength(0);
      expect(emitted(PipelineEvents.SUMMARY_COMPLETE)).toHaveLength(0);
      expect(llmInUse).toBe(0);
    });
  });

  it('drops queued work when ingestion fails', () => {
    states.s1 = makeState('s1', '2026-01-01T00:00:00.000Z');
    service.streamTrigger({ stateId: 's1' });

    service.ingestionFailed({ stateId: 's1', reason: 'boom' });

    expect(service.waiting).toHaveLength(0);
    expect(inferenceCount.setPendingLlmOrder).toHaveBeenCalledWith(null);
  });
});
