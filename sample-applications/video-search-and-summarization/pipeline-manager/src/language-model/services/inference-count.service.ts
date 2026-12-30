// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Injectable } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { EventEmitter2 } from '@nestjs/event-emitter';
import { AppEvents } from 'src/events/app.events';

export interface InferenceConfig {
  model: string;
  ip: string;
}

/**
 * Process-wide VLM/LLM request accounting. The limits apply across every
 * summary, not per video: each in-flight model request holds one slot.
 */
@Injectable()
export class InferenceCountService {
  private vlmProcessCount: number = 0;
  private llmProcessCount: number = 0;

  maxVlmConcurrent: number = Number(
    this.$config.get<number>('openai.vlmCaptioning.concurrent'),
  );
  maxLlmConcurrent: number = Number(
    this.$config.get<number>('openai.llmSummarization.concurrent'),
  );

  private useVlmForInference: boolean = false;

  private vlmConfig: InferenceConfig | null = null;
  private llmConfig: InferenceConfig | null = null;

  // Request order of the oldest LLM job waiting for a slot. When VLM and LLM
  // share one model server, captioning for newer requests yields to it so a
  // finished video's final summary is not starved by later videos' captions.
  private pendingLlmOrder: number | null = null;

  constructor(
    private $config: ConfigService,
    private $emitter: EventEmitter2,
  ) {}

  setVlmConfig(config: InferenceConfig) {
    this.vlmConfig = config;
    this.configEqualityCheck();
  }

  setLlmConfig(config: InferenceConfig) {
    this.llmConfig = config;
    this.configEqualityCheck();
  }

  getVlmCount() {
    return this.vlmProcessCount;
  }

  getLlmCount() {
    return this.llmProcessCount;
  }

  isSharedModel() {
    return this.useVlmForInference;
  }

  hasVlmSlots() {
    return this.vlmProcessCount < this.maxVlmConcurrent;
  }

  hasLlmSlots() {
    return this.useVlmForInference
      ? this.hasVlmSlots()
      : this.llmProcessCount < this.maxLlmConcurrent;
  }

  /** Takes an LLM slot if one is free; pair every `true` with `releaseLlm()`. */
  tryAcquireLlm(): boolean {
    if (!this.hasLlmSlots()) {
      return false;
    }
    this.incrementLlmProcessCount();
    return true;
  }

  releaseLlm() {
    this.decrementLlmProcessCount();
  }

  setPendingLlmOrder(order: number | null) {
    this.pendingLlmOrder = order;
  }

  /** True when a caption with `order` should leave a shared slot to the LLM. */
  shouldVlmYieldToLlm(order: number): boolean {
    return (
      this.useVlmForInference &&
      this.pendingLlmOrder !== null &&
      this.pendingLlmOrder <= order
    );
  }

  private configEqualityCheck() {
    if (!this.vlmConfig || !this.llmConfig) {
      this.useVlmForInference = false;
    } else if (
      this.vlmConfig.model === this.llmConfig.model &&
      this.vlmConfig.ip === this.llmConfig.ip
    ) {
      this.useVlmForInference = true;
    } else {
      this.useVlmForInference = false;
    }

    console.log('EQUALITY', this.useVlmForInference);
  }

  incrementVlmProcessCount() {
    this.vlmProcessCount++;
  }

  incrementLlmProcessCount() {
    this.llmProcessCount++;
    if (this.useVlmForInference) {
      this.incrementVlmProcessCount();
    }
  }

  decrementVlmProcessCount() {
    if (this.vlmProcessCount > 0) {
      this.vlmProcessCount--;
      this.slotReleased();
    }
  }

  decrementLlmProcessCount() {
    if (this.llmProcessCount > 0) {
      this.llmProcessCount--;
      if (this.useVlmForInference) {
        this.decrementVlmProcessCount();
      } else {
        this.slotReleased();
      }
    }
  }

  private slotReleased() {
    this.$emitter.emit(AppEvents.INFERENCE_SLOT_RELEASED);
  }
}
