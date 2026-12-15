// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { ConfigService } from '@nestjs/config';
import { FEATURE_STATE } from './features.model';
import { FeaturesService } from './features.service';

const make = (
  summary: FEATURE_STATE,
  search: FEATURE_STATE,
  index?: string,
) => {
  const values: Record<string, unknown> = {
    'features.summary': summary,
    'features.search': search,
    'search.vsIndexName': index,
  };
  return new FeaturesService({
    get: (key: string) => values[key],
  } as unknown as ConfigService);
};

describe('FeaturesService', () => {
  it.each([
    [
      'unified',
      FEATURE_STATE.ON,
      FEATURE_STATE.ON,
      'video_summary_embeddings',
      true,
    ],
    [
      'dual',
      FEATURE_STATE.ON,
      FEATURE_STATE.ON,
      'video_frame_embeddings',
      false,
    ],
    ['summary', FEATURE_STATE.ON, FEATURE_STATE.OFF, undefined, false],
    [
      'search',
      FEATURE_STATE.OFF,
      FEATURE_STATE.ON,
      'video_frame_embeddings',
      false,
    ],
  ])(
    'embeds chunk captions only in unified mode (%s)',
    (_mode, summary, search, index, expected) => {
      expect(make(summary, search, index).embedsChunkCaptions()).toBe(expected);
    },
  );
});
