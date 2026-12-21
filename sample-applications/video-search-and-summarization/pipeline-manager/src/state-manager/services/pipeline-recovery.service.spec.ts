// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Test, TestingModule } from '@nestjs/testing';
import { EventEmitter2 } from '@nestjs/event-emitter';
import { PipelineEvents } from 'src/events/Pipeline.events';
import { EvamService } from 'src/evam/services/evam.service';
import { StateActionStatus } from '../models/state.model';
import { PipelineRecoveryService } from './pipeline-recovery.service';
import { StateService } from './state.service';

const { NA, READY, IN_PROGRESS, COMPLETE, ERROR, QUEUED } = StateActionStatus;

describe('PipelineRecoveryService', () => {
  let service: PipelineRecoveryService;
  let states: any[];
  let loaded: boolean;
  let stateService: Record<string, jest.Mock>;
  let evam: { abortPipeline: jest.Mock };
  let emitter: { emit: jest.Mock };

  const state = (
    stateId: string,
    minute: number,
    chunking: StateActionStatus,
    summarizing: StateActionStatus = READY,
    extra: Record<string, any> = {},
  ) => ({
    stateId,
    createdAt: `2026-01-01T00:${String(minute).padStart(2, '0')}:00.000Z`,
    status: { chunking, summarizing },
    frameSummaries: {},
    systemConfig: {},
    ...extra,
  });

  const emitted = (event: string) =>
    emitter.emit.mock.calls
      .filter(([name]) => name === event)
      .map(([, payload]) => payload);

  beforeEach(async () => {
    states = [];
    loaded = true;
    stateService = {
      isLoaded: jest.fn(() => loaded),
      fetchAll: jest.fn(() => [...states]),
      resetForReingest: jest.fn(),
      resetInterruptedWork: jest.fn(),
      settleUnfinishedWork: jest.fn(() => false),
      saveToDB: jest.fn(),
    };
    evam = { abortPipeline: jest.fn().mockResolvedValue(undefined) };
    emitter = { emit: jest.fn() };

    const module: TestingModule = await Test.createTestingModule({
      providers: [
        PipelineRecoveryService,
        { provide: StateService, useValue: stateService },
        { provide: EvamService, useValue: evam },
        { provide: EventEmitter2, useValue: emitter },
      ],
    }).compile();

    service = module.get(PipelineRecoveryService);
  });

  it('waits until states are loaded and runs only once', () => {
    states = [state('a', 0, QUEUED)];
    loaded = false;
    service.recoverOnce();
    expect(stateService.fetchAll).not.toHaveBeenCalled();

    loaded = true;
    service.recoverOnce();
    service.recoverOnce();
    expect(stateService.fetchAll).toHaveBeenCalledTimes(1);
  });

  it('re-ingests unfinished ingestion in request order and aborts the old pipeline', () => {
    states = [
      state('newer', 5, IN_PROGRESS, READY, { evamProcessId: 'evam-1' }),
      state('older', 1, QUEUED),
    ];

    service.recoverOnce();

    expect(evam.abortPipeline).toHaveBeenCalledWith('evam-1');
    expect(stateService.resetForReingest.mock.calls).toEqual([
      ['older'],
      ['newer'],
    ]);
    expect(emitted(PipelineEvents.SUMMARY_PIPELINE_START)).toEqual([
      'older',
      'newer',
    ]);
  });

  it('resumes captioning and summarizing after ingestion completed', () => {
    states = [state('a', 0, COMPLETE, IN_PROGRESS)];

    service.recoverOnce();

    expect(stateService.resetInterruptedWork).toHaveBeenCalledWith('a');
    expect(emitted(PipelineEvents.CHUNKING_COMPLETE)).toEqual([['a']]);
    expect(stateService.resetForReingest).not.toHaveBeenCalled();
  });

  it('re-triggers an unfinished audio summary before resuming', () => {
    states = [
      state('a', 0, COMPLETE, READY, {
        systemConfig: {
          audioModel: 'whisper',
          audioUseFullTranscriptSummary: true,
        },
        audio: {
          transcript: [{ text: 'hi' }],
          transcriptSummaryStatus: IN_PROGRESS,
        },
      }),
    ];

    service.recoverOnce();

    expect(emitted(PipelineEvents.AUDIO_SUMMARY_TRIGGER)).toEqual([
      { stateId: 'a' },
    ]);
    expect(emitted(PipelineEvents.CHUNKING_COMPLETE)).toEqual([['a']]);
  });

  it.each([
    ['legacy rows', state('a', 0, NA)],
    ['failed ingestion', state('a', 0, ERROR)],
    ['completed summaries', state('a', 0, COMPLETE, COMPLETE)],
    ['failed summaries', state('a', 0, COMPLETE, ERROR)],
    [
      'finished caption-only runs',
      state('a', 0, COMPLETE, NA, {
        systemConfig: { produceFinalSummary: false },
        frameSummaries: { x: { status: COMPLETE } },
      }),
    ],
  ])('leaves %s alone', (_label, row) => {
    states = [row];

    service.recoverOnce();

    expect(emitter.emit).not.toHaveBeenCalled();
    expect(stateService.resetForReingest).not.toHaveBeenCalled();
    expect(stateService.resetInterruptedWork).not.toHaveBeenCalled();
  });

  it('settles stale running work of failed rows without resuming them', () => {
    states = [state('a', 0, ERROR, ERROR), state('b', 1, ERROR, ERROR)];
    stateService.settleUnfinishedWork.mockImplementation(
      (id: string) => id === 'a',
    );

    service.recoverOnce();

    expect(stateService.settleUnfinishedWork.mock.calls).toEqual([['a'], ['b']]);
    expect(stateService.saveToDB.mock.calls).toEqual([['a']]);
    expect(emitter.emit).not.toHaveBeenCalled();
    expect(stateService.resetInterruptedWork).not.toHaveBeenCalled();
  });

  it('keeps going when one state cannot be recovered', () => {
    states = [state('bad', 0, QUEUED), state('good', 1, QUEUED)];
    stateService.resetForReingest.mockImplementationOnce(() => {
      throw new Error('boom');
    });

    service.recoverOnce();

    expect(emitted(PipelineEvents.SUMMARY_PIPELINE_START)).toEqual(['good']);
  });
});
