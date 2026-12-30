// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
export enum AppEvents {
  TICK = 'app.tick',
  FAST_TICK = 'app.fastTick',

  SUMMARY_REMOVED = 'app.summary.removed',

  /** An inference slot was freed; queues re-run dispatch. No payload. */
  INFERENCE_SLOT_RELEASED = 'app.inference.slotReleased',

  /** Persisted summary states were loaded at startup. No payload. */
}
