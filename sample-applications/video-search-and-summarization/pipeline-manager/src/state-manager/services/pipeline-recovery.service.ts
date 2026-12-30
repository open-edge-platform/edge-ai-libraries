// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Injectable, Logger } from '@nestjs/common';
import { EventEmitter2, OnEvent } from '@nestjs/event-emitter';
import { AppEvents } from 'src/events/app.events';
import { PipelineEvents } from 'src/events/Pipeline.events';
import { EvamService } from 'src/evam/services/evam.service';
import { State, StateActionStatus } from '../models/state.model';
import { StateService } from './state.service';
import { requestOrder } from '../queues/queue-order';

const settled = (status?: StateActionStatus) =>
  status === StateActionStatus.COMPLETE || status === StateActionStatus.ERROR;

/**
 * Queues live only in memory, so a restart used to leave every unfinished
 * summary stuck. Once the persisted states are loaded this re-queues them in
 * request order: requests that had not finished ingesting start over, and
 * requests past ingestion resume captioning and summarizing where they were.
 */
@Injectable()
export class PipelineRecoveryService {
  private recovered = false;

  constructor(
    private $state: StateService,
    private $evam: EvamService,
    private $emitter: EventEmitter2,
  ) {}

  // Driven by the tick rather than a "loaded" event: states can finish
  // loading before event listeners are registered, and the event would be lost.
  @OnEvent(AppEvents.TICK)
  recoverOnce() {
    if (this.recovered || !this.$state.isLoaded()) {
      return;
    }
    this.recovered = true;

    const states = this.$state
      .fetchAll()
      .sort(
        (a, b) =>
          requestOrder(a) - requestOrder(b) ||
          a.stateId.localeCompare(b.stateId),
      );

    let reingested = 0;
    let resumed = 0;
    for (const state of states) {
      try {
        const action = this.recover(state);
        if (action === 'reingest') reingested++;
        if (action === 'resume') resumed++;
      } catch (error) {
        Logger.error(
          `Could not recover summary ${state.stateId}`,
          error instanceof Error ? error.stack : String(error),
          PipelineRecoveryService.name,
        );
      }
    }

    if (reingested + resumed > 0) {
      Logger.log(
        `Recovered unfinished summaries: ${reingested} re-ingesting, ${resumed} resuming`,
        PipelineRecoveryService.name,
      );
    }
  }

  private recover(state: State): 'reingest' | 'resume' | null {
    const { stateId, status } = state;

    // Rows written before ingestion tracking existed start at NA; their
    // progress cannot be trusted, so they are left as they are.
    if (status.chunking === StateActionStatus.NA) {
      return null;
    }

    if (status.chunking === StateActionStatus.ERROR) {
      // Rows that failed before failures settled their unfinished work.
      if (this.$state.settleUnfinishedWork(stateId)) {
        void this.$state.saveToDB(stateId);
      }
      return null;
    }

    if (settled(status.summarizing)) {
      return null;
    }

    const captionsPending = Object.values(state.frameSummaries ?? {}).some(
      (el) =>
        el.status === StateActionStatus.READY ||
        el.status === StateActionStatus.IN_PROGRESS,
    );
    if (
      state.systemConfig.produceFinalSummary === false &&
      status.chunking === StateActionStatus.COMPLETE &&
      !captionsPending
    ) {
      return null;
    }

    if (status.chunking !== StateActionStatus.COMPLETE) {
      if (state.evamProcessId) {
        void this.$evam.abortPipeline(state.evamProcessId);
      }
      this.$state.resetForReingest(stateId);
      this.$emitter.emit(PipelineEvents.SUMMARY_PIPELINE_START, stateId);
      return 'reingest';
    }

    this.$state.resetInterruptedWork(stateId);

    const audio = state.audio;
    if (
      state.systemConfig.audioModel &&
      state.systemConfig.audioUseFullTranscriptSummary &&
      state.systemConfig.produceFinalSummary !== false &&
      audio?.transcript?.length &&
      !settled(audio.transcriptSummaryStatus)
    ) {
      this.$emitter.emit(PipelineEvents.AUDIO_SUMMARY_TRIGGER, { stateId });
    }

    this.$emitter.emit(PipelineEvents.CHUNKING_COMPLETE, [stateId]);
    return 'resume';
  }
}
