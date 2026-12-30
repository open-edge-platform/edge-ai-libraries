// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Injectable, Logger } from '@nestjs/common';
import {
  SummaryQueueItem,
  SummaryQueueTaskType,
} from 'src/evam/models/message-broker.model';
import { LlmService } from 'src/language-model/services/llm.service';
import { StateService } from '../services/state.service';
import { EventEmitter2, OnEvent } from '@nestjs/event-emitter';
import {
  ChunkingFailedEvent,
  PipelineDTOBase,
  PipelineEvents,
} from 'src/events/Pipeline.events';
import { AppEvents } from 'src/events/app.events';
import { Subject } from 'rxjs';
import { ConfigService } from '@nestjs/config';
import { InferenceCountService } from 'src/language-model/services/inference-count.service';
import { State, StateActionStatus } from '../models/state.model';
import { TemplateService } from 'src/language-model/services/template.service';
import { isIngestionFailed, requestOrder, retryDelayMs } from './queue-order';

interface SummaryJob extends SummaryQueueItem {
  order: number;
  attempts: number;
  notBefore: number;
}

@Injectable()
export class SummaryQueueService {
  waiting: SummaryJob[] = [];
  processing: SummaryJob[] = [];

  promptingFor = this.$config.get<string>('openai.usecase')! + 'Summary';

  private readonly maxRetries: number = Number(
    this.$config.get<number>('pipeline.inferenceMaxRetries') ?? 3,
  );

  private dispatchScheduled = false;

  constructor(
    private $config: ConfigService,
    private $state: StateService,
    private $llm: LlmService,
    private $template: TemplateService,
    private $emitter: EventEmitter2,
    private $inferenceCount: InferenceCountService,
  ) {}

  @OnEvent(PipelineEvents.SUMMARY_TRIGGER)
  streamTrigger({ stateId }: PipelineDTOBase) {
    const state = this.$state.fetch(stateId);

    if (
      !state ||
      this.isQueued(stateId, 'videoSummary') ||
      state.status.summarizing === StateActionStatus.IN_PROGRESS ||
      state.status.summarizing === StateActionStatus.COMPLETE ||
      state.status.summarizing === StateActionStatus.ERROR
    ) {
      return;
    }

    // Skip final summary if produceFinalSummary is disabled
    if (state.systemConfig.produceFinalSummary === false) {
      this.$state.updateSummaryStatus(stateId, StateActionStatus.NA);
      return;
    }

    this.enqueue(state, 'videoSummary');
  }

  @OnEvent(PipelineEvents.AUDIO_SUMMARY_TRIGGER)
  audioSummaryTrigger({ stateId }: PipelineDTOBase) {
    const state = this.$state.fetch(stateId);

    if (
      !state?.audio?.transcript.length ||
      this.isQueued(stateId, 'audioTranscriptSummary')
    ) {
      return;
    }

    this.enqueue(state, 'audioTranscriptSummary');
  }

  private enqueue(state: State, taskType: SummaryQueueTaskType) {
    // Queued by request age like every other stage, so a newer video's audio
    // summary cannot jump ahead of an older video's final summary.
    this.waiting.push({
      stateId: state.stateId,
      taskType,
      order: requestOrder(state),
      attempts: 0,
      notBefore: 0,
    });
    this.scheduleDispatch();
  }

  private isQueued(stateId: string, taskType: SummaryQueueTaskType) {
    const match = (el: SummaryJob) =>
      el.stateId === stateId && el.taskType === taskType;
    return this.waiting.some(match) || this.processing.some(match);
  }

  @OnEvent(AppEvents.SUMMARY_REMOVED)
  removeSummary(stateId: string) {
    this.waiting = this.waiting.filter((el) => el.stateId !== stateId);
    this.processing = this.processing.filter((el) => el.stateId !== stateId);
    this.refreshPendingOrder();
  }

  @OnEvent(PipelineEvents.CHUNKING_FAILED)
  ingestionFailed({ stateId }: ChunkingFailedEvent) {
    this.removeSummary(stateId);
  }

  @OnEvent(AppEvents.INFERENCE_SLOT_RELEASED)
  slotReleased() {
    this.scheduleDispatch();
  }

  @OnEvent(PipelineEvents.AUDIO_SUMMARY_COMPLETE)
  audioSummaryComplete() {
    // The matching video summary may now be ready.
    this.scheduleDispatch();
  }

  private scheduleDispatch() {
    if (this.dispatchScheduled) {
      return;
    }
    this.dispatchScheduled = true;
    setImmediate(() => {
      this.dispatchScheduled = false;
      this.processQueue();
    });
  }

  /** Starts the oldest ready summaries while LLM slots are free. */
  @OnEvent(AppEvents.FAST_TICK)
  processQueue() {
    for (;;) {
      const next = this.nextReady(Date.now());
      if (!next) {
        this.$inferenceCount.setPendingLlmOrder(null);
        return;
      }

      if (!this.$inferenceCount.tryAcquireLlm()) {
        // With a shared VLM/LLM model this holds back newer captions so the
        // older request's summary gets the next free slot.
        this.$inferenceCount.setPendingLlmOrder(next.order);
        return;
      }

      this.waiting.splice(this.waiting.indexOf(next), 1);
      this.processing.push(next);
      void this.run(next);
    }
  }

  private refreshPendingOrder() {
    if (!this.nextReady(Date.now())) {
      this.$inferenceCount.setPendingLlmOrder(null);
    }
  }

  private nextReady(now: number): SummaryJob | null {
    let best: SummaryJob | null = null;
    for (const item of this.waiting) {
      if (item.notBefore > now || !this.isQueueItemReady(item)) {
        continue;
      }
      if (!best || this.compare(item, best) < 0) {
        best = item;
      }
    }
    return best;
  }

  private compare(a: SummaryJob, b: SummaryJob) {
    const taskRank = (item: SummaryJob) =>
      item.taskType === 'audioTranscriptSummary' ? 0 : 1;
    return (
      a.order - b.order ||
      a.stateId.localeCompare(b.stateId) ||
      taskRank(a) - taskRank(b)
    );
  }

  private async run(item: SummaryJob) {
    try {
      if (item.taskType === 'audioTranscriptSummary') {
        await this.runAudioTranscriptSummary(item);
      } else {
        await this.runVideoSummary(item);
      }
    } catch (error) {
      this.handleFailure(item, error);
    } finally {
      this.removeProcessingItem(item);
      // Released after the bookkeeping so the slot-released dispatch sees
      // the final queue state.
      this.$inferenceCount.releaseLlm();
    }
  }

  private isCurrent(item: SummaryJob) {
    return this.processing.includes(item) && this.$state.exists(item.stateId);
  }

  private async runVideoSummary(item: SummaryJob) {
    const { stateId } = item;
    const state = this.$state.fetch(stateId);
    if (!state) {
      return;
    }

    const captions = Object.values(state.frameSummaries)
      .filter(
        (el) => el.status === StateActionStatus.COMPLETE && el.summary?.trim(),
      )
      .sort((a, b) => +a.startFrame - +b.startFrame)
      .map((el) => el.summary);

    if (captions.length === 0) {
      this.$state.setSummaryError(
        stateId,
        'No frame captions were generated for this video',
      );
      return;
    }

    // A retry must not append to the text streamed by the failed attempt.
    this.$state.resetSummary(stateId);
    this.$emitter.emit(PipelineEvents.SUMMARY_PROCESSING, { stateId });

    this.$state.addTextInferenceConfig(stateId, this.$llm.getInferenceConfig());

    let mapPrompt = state.systemConfig.summaryMapPrompt;
    if (this.shouldUseAudioTranscriptSummary(state)) {
      const audioSummary = state.audio?.transcriptSummary ?? '';
      const audioBlock = `\nThe following is a summary of the video's spoken audio. Integrate relevant dialogue, narration, or spoken context naturally with the visual observations.\n\nAudio Transcript Summary:\n${audioSummary}\n`;
      mapPrompt = mapPrompt.replaceAll('%audio_summary%', audioBlock);
    } else {
      mapPrompt = mapPrompt.replaceAll('%audio_summary%', '');
    }

    let summary = '';
    const streamer = new Subject<string>();
    streamer.subscribe((chunk) => {
      if (!this.isCurrent(item)) {
        return;
      }
      summary += chunk;
      this.$emitter.emit(PipelineEvents.SUMMARY_STREAM, {
        stateId,
        streamChunk: chunk,
      });
    });

    await this.$llm.summarizeMapReduce(
      captions,
      mapPrompt,
      state.systemConfig.summaryReducePrompt,
      state.systemConfig.summarySinglePrompt,
      streamer,
      this.mapReduceSlots(),
    );

    if (!this.isCurrent(item)) {
      return;
    }
    if (!summary.trim()) {
      throw new Error('LLM returned an empty summary');
    }

    this.$emitter.emit(PipelineEvents.SUMMARY_COMPLETE, { stateId, summary });
  }

  private async runAudioTranscriptSummary(item: SummaryJob) {
    const { stateId } = item;
    const state = this.$state.fetch(stateId);

    if (!state?.audio || state.audio.transcript.length === 0) {
      this.$emitter.emit(PipelineEvents.AUDIO_SUMMARY_COMPLETE, { stateId });
      return;
    }

    this.$state.audioTranscriptSummaryProcessing(stateId);

    const transcripts = state.audio.transcript
      .map((el) =>
        [el.id, `${el.startTime} --> ${el.endTime}`, el.text].join('\n'),
      )
      .join('\n\n');

    let audioSummary = '';
    const streamer = new Subject<string>();
    streamer.subscribe((chunk) => {
      audioSummary += chunk;
    });

    const { mapPrompt, reducePrompt, singlePrompt } =
      this.getAudioTranscriptPrompts(state);

    await this.$llm.summarizeMapReduce(
      [transcripts],
      mapPrompt,
      reducePrompt,
      singlePrompt,
      streamer,
      this.mapReduceSlots(),
    );

    if (!this.isCurrent(item)) {
      return;
    }
    if (!audioSummary.trim()) {
      throw new Error('LLM returned an empty audio transcript summary');
    }

    this.$state.audioTranscriptSummaryComplete(stateId, audioSummary);
    this.$emitter.emit(PipelineEvents.AUDIO_SUMMARY_COMPLETE, { stateId });
  }

  /** Extra map workers only run on LLM slots nobody else is waiting for. */
  private mapReduceSlots() {
    return {
      tryAcquire: () => this.$inferenceCount.tryAcquireLlm(),
      release: () => this.$inferenceCount.releaseLlm(),
    };
  }

  private handleFailure(item: SummaryJob, error: unknown) {
    const { stateId, taskType } = item;
    const message = error instanceof Error ? error.message : String(error);

    if (!this.isCurrent(item)) {
      return;
    }

    item.attempts++;

    if (item.attempts > this.maxRetries) {
      Logger.error(
        `${taskType} for ${stateId} failed after ${item.attempts} attempts: ${message}`,
        undefined,
        SummaryQueueService.name,
      );
      if (taskType === 'audioTranscriptSummary') {
        // The video summary continues without the audio context.
        this.$state.audioTranscriptSummaryError(stateId);
        this.$emitter.emit(PipelineEvents.AUDIO_SUMMARY_COMPLETE, { stateId });
      } else {
        this.$state.setSummaryError(
          stateId,
          `Summary generation failed: ${message}`,
        );
      }
      return;
    }

    const delay = retryDelayMs(item.attempts);
    Logger.warn(
      `Retrying ${taskType} for ${stateId} in ${delay} ms (attempt ${item.attempts}/${this.maxRetries}): ${message}`,
      SummaryQueueService.name,
    );

    if (taskType === 'videoSummary') {
      this.$state.updateSummaryStatus(stateId, StateActionStatus.READY);
    }

    item.notBefore = Date.now() + delay;
    this.waiting.push(item);
    setTimeout(() => this.scheduleDispatch(), delay).unref?.();
  }

  private removeProcessingItem(item: SummaryJob) {
    const processingIndex = this.processing.indexOf(item);
    if (processingIndex > -1) {
      this.processing.splice(processingIndex, 1);
    }
  }

  private shouldUseAudioTranscriptSummary(state: State): boolean {
    return Boolean(
      state.systemConfig.audioModel &&
        state.systemConfig.audioUseFullTranscriptSummary &&
        state.audio?.transcript.length,
    );
  }

  private isQueueItemReady(item: SummaryJob): boolean {
    const state = this.$state.fetch(item.stateId);

    if (!state || isIngestionFailed(state)) {
      return false;
    }

    if (item.taskType === 'audioTranscriptSummary') {
      return Boolean(state.audio && state.audio.transcript.length > 0);
    }

    if (!this.shouldUseAudioTranscriptSummary(state)) {
      return true;
    }

    // Wait for the audio summary to finish either way; a failed audio summary
    // must not block the video summary.
    const audioStatus = state.audio?.transcriptSummaryStatus;
    return (
      audioStatus === StateActionStatus.COMPLETE ||
      audioStatus === StateActionStatus.ERROR
    );
  }

  private getAudioTranscriptPrompts(state: State): {
    mapPrompt: string;
    reducePrompt: string;
    singlePrompt: string;
  } {
    const useCase = this.$config.get<string>('openai.usecase') ?? 'default';

    const mapPrompt =
      state.systemConfig.audioSummaryMapPrompt ||
      this.$template.getTemplate(`${useCase}AudioSummary`) ||
      this.$template.getTemplate('defaultAudioSummary') ||
      state.systemConfig.summaryMapPrompt;

    const reducePrompt =
      state.systemConfig.audioSummaryReducePrompt ||
      this.$template.getTemplate(`${useCase}AudioReduce`) ||
      this.$template.getTemplate('defaultAudioReduce') ||
      state.systemConfig.summaryReducePrompt;

    const singlePrompt =
      state.systemConfig.audioSummarySinglePrompt ||
      this.$template.getTemplate(`${useCase}AudioSingle`) ||
      this.$template.getTemplate('defaultAudioSingle') ||
      state.systemConfig.summarySinglePrompt;

    return { mapPrompt, reducePrompt, singlePrompt };
  }
}
