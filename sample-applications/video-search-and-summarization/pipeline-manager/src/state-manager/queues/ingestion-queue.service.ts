// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { EventEmitter2, OnEvent } from '@nestjs/event-emitter';
import { AppEvents } from 'src/events/app.events';
import {
  ChunkingFailedEvent,
  PipelineEvents,
} from 'src/events/Pipeline.events';
import { StateService } from '../services/state.service';
import { requestOrder } from './queue-order';

/**
 * Limits how many summaries ingest at once. Ingestion (EVAM frame extraction
 * plus audio transcription) is the first step of every summary; without a
 * limit, N requests start N pipelines and all of them slow down together.
 * Waiting requests are admitted in request order and show a queue position.
 */
@Injectable()
export class IngestionQueueService {
  private waiting: string[] = [];
  private active = new Set<string>();

  readonly limit: number = Number(
    this.$config.get<number>('pipeline.ingestConcurrent') ?? 2,
  );

  constructor(
    private $config: ConfigService,
    private $state: StateService,
    private $emitter: EventEmitter2,
  ) {}

  @OnEvent(PipelineEvents.SUMMARY_PIPELINE_START)
  enqueue(stateId: string) {
    if (this.active.has(stateId) || this.waiting.includes(stateId)) {
      return;
    }
    if (!this.$state.fetch(stateId)) {
      return;
    }

    this.$state.markIngestionQueued(stateId);
    this.waiting.push(stateId);
    this.waiting.sort(
      (a, b) =>
        requestOrder(this.$state.fetch(a)) - requestOrder(this.$state.fetch(b)),
    );
    this.dispatch();
  }

  @OnEvent(PipelineEvents.CHUNKING_COMPLETE)
  ingestionComplete(stateIds: string[]) {
    stateIds.forEach((stateId) => this.release(stateId));
  }

  @OnEvent(PipelineEvents.CHUNKING_FAILED)
  ingestionFailed({ stateId }: ChunkingFailedEvent) {
    this.release(stateId);
  }

  @OnEvent(AppEvents.SUMMARY_REMOVED)
  summaryRemoved(stateId: string) {
    this.release(stateId);
  }

  isQueued(stateId: string) {
    return this.waiting.includes(stateId);
  }

  activeCount() {
    return this.active.size;
  }

  private release(stateId: string) {
    const wasWaiting = this.waiting.includes(stateId);
    this.waiting = this.waiting.filter((id) => id !== stateId);
    if (this.active.delete(stateId) || wasWaiting) {
      this.dispatch();
    }
  }

  private dispatching = false;
  private dispatchAgain = false;

  private dispatch() {
    // INGESTION_START handlers can fail synchronously and release a slot,
    // which re-enters here; finish the current pass and loop instead.
    if (this.dispatching) {
      this.dispatchAgain = true;
      return;
    }
    this.dispatching = true;
    try {
      do {
        this.dispatchAgain = false;
        this.admit();
      } while (this.dispatchAgain);
    } finally {
      this.dispatching = false;
    }
  }

  private admit() {
    while (this.active.size < this.limit && this.waiting.length > 0) {
      const stateId = this.waiting.shift()!;
      if (!this.$state.fetch(stateId)) {
        continue;
      }
      this.active.add(stateId);
      this.$state.setQueuePosition(stateId, null);
      Logger.log(
        `Ingestion started for ${stateId} (${this.active.size}/${this.limit} active, ${this.waiting.length} waiting)`,
        IngestionQueueService.name,
      );
      this.$emitter.emit(PipelineEvents.INGESTION_START, stateId);
    }

    this.waiting.forEach((stateId, index) =>
      this.$state.setQueuePosition(stateId, index + 1),
    );
  }
}
