// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Test, TestingModule } from '@nestjs/testing';
import { ConfigService } from '@nestjs/config';
import { EventEmitter2 } from '@nestjs/event-emitter';
import { PipelineEvents } from 'src/events/Pipeline.events';
import { StateService } from '../services/state.service';
import { IngestionQueueService } from './ingestion-queue.service';

describe('IngestionQueueService', () => {
  let service: IngestionQueueService;
  let states: Record<string, { createdAt: string }>;
  let positions: Record<string, number | null>;
  let stateService: Record<string, jest.Mock>;
  let emitter: { emit: jest.Mock };

  const started = () =>
    emitter.emit.mock.calls
      .filter(([event]) => event === PipelineEvents.INGESTION_START)
      .map(([, stateId]) => stateId);

  const create = (stateId: string, minute: number) => {
    states[stateId] = {
      createdAt: `2026-01-01T00:${String(minute).padStart(2, '0')}:00.000Z`,
    };
  };

  beforeEach(async () => {
    states = {};
    positions = {};
    stateService = {
      fetch: jest.fn((id: string) => states[id]),
      markIngestionQueued: jest.fn(),
      setQueuePosition: jest.fn((id: string, position: number | null) => {
        positions[id] = position;
      }),
    };
    emitter = { emit: jest.fn() };

    const module: TestingModule = await Test.createTestingModule({
      providers: [
        IngestionQueueService,
        { provide: StateService, useValue: stateService },
        { provide: EventEmitter2, useValue: emitter },
        {
          provide: ConfigService,
          useValue: {
            get: jest.fn((key: string) =>
              key === 'pipeline.ingestConcurrent' ? 2 : undefined,
            ),
          },
        },
      ],
    }).compile();

    service = module.get(IngestionQueueService);
  });

  it('admits up to the limit and queues the rest with positions', () => {
    ['a', 'b', 'c', 'd'].forEach((id, i) => {
      create(id, i);
      service.enqueue(id);
    });

    expect(started()).toEqual(['a', 'b']);
    expect(stateService.markIngestionQueued).toHaveBeenCalledTimes(4);
    expect(positions).toEqual({ a: null, b: null, c: 1, d: 2 });
    expect(service.activeCount()).toBe(2);
  });

  it('admits waiting requests in request order', () => {
    create('a', 0);
    create('b', 1);
    create('late', 9);
    create('early', 5);
    ['a', 'b', 'late', 'early'].forEach((id) => service.enqueue(id));

    expect(positions).toMatchObject({ early: 1, late: 2 });

    service.ingestionComplete(['a']);
    expect(started()).toEqual(['a', 'b', 'early']);
    expect(positions.late).toBe(1);
  });

  it.each([
    ['completes', (s: IngestionQueueService) => s.ingestionComplete(['a'])],
    [
      'fails',
      (s: IngestionQueueService) =>
        s.ingestionFailed({ stateId: 'a', reason: 'x' }),
    ],
    ['is removed', (s: IngestionQueueService) => s.summaryRemoved('a')],
  ])('frees the slot when ingestion %s', (_label, finish) => {
    ['a', 'b', 'c'].forEach((id, i) => {
      create(id, i);
      service.enqueue(id);
    });

    finish(service);

    expect(started()).toEqual(['a', 'b', 'c']);
    expect(service.isQueued('c')).toBe(false);
  });

  it('removes a waiting request and renumbers the queue', () => {
    ['a', 'b', 'c', 'd'].forEach((id, i) => {
      create(id, i);
      service.enqueue(id);
    });

    service.summaryRemoved('c');

    expect(service.isQueued('c')).toBe(false);
    expect(positions.d).toBe(1);
    expect(started()).toEqual(['a', 'b']);
  });

  it('ignores duplicates and unknown states', () => {
    create('a', 0);
    service.enqueue('a');
    service.enqueue('a');
    service.enqueue('missing');

    expect(started()).toEqual(['a']);
    expect(stateService.markIngestionQueued).toHaveBeenCalledTimes(1);
  });

  it('keeps admitting when a start fails synchronously', () => {
    ['a', 'b', 'c'].forEach((id, i) => create(id, i));
    emitter.emit.mockImplementation((event: string, stateId: string) => {
      if (event === PipelineEvents.INGESTION_START && stateId === 'a') {
        service.ingestionFailed({ stateId, reason: 'no data store' });
      }
    });

    ['a', 'b', 'c'].forEach((id) => service.enqueue(id));

    expect(started()).toEqual(['a', 'b', 'c']);
    expect(service.activeCount()).toBe(2);
  });
});
