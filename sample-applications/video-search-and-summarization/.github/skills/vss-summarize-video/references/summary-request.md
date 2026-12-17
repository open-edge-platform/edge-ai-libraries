<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# `POST /manager/summary` request schema

Source: `pipeline-manager/src/summary/models/*` (`SummaryPipelineDTO`).

```jsonc
{
  "title": "string",                 // REQUIRED: 400 "Title is required" if absent
  "videoId": "string",               // optional; if given it must exist (else 404)

  "sampling": {                      // REQUIRED block
    "chunkDuration": 18,             // REQUIRED: seconds per chunk
    "samplingFrame": 6,              // REQUIRED: frames sampled per chunk
    "frameOverlap": 0,               // optional: overlap frame count; omitted → saved /app/settings value, then env default
    "multiFrame": 6,                 // optional: batch size; if sent MUST equal frameOverlap + samplingFrame, else derived
    "videoStart": 0,                 // optional: clip start (s)
    "videoEnd": 120                  // optional: clip end (s)
  },

  "evam": {                         // optional; omitted → saved /app/settings value, then object_detection
    "evamPipeline": "object_detection"  // "object_detection" | "video_ingestion"; unknown value → 400
  },

  "prompts": {                      // optional: all fields optional overrides
    "framePrompt": "string",
    "summaryMapPrompt": "string",
    "summaryReducePrompt": "string",
    "summarySinglePrompt": "string",
    "audioSummaryMapPrompt": "string",
    "audioSummaryReducePrompt": "string",
    "audioSummarySinglePrompt": "string"
  },

  "audio": {                        // optional
    "audioModel": "whisper-base",    // deploy-time ASR model (ASR_MODEL); 2026.x serves one model per instance
    "useFullTranscriptSummary": false
  },

  "produceFinalSummary": true       // optional; true = LLM map-reduce into one final summary,
                                     // false = keep only per-chunk summaries
}
```

Response: `{ "summaryPipelineId": "<stateId>" }` - use it as `stateId` for
`GET /manager/summary/{stateId}` and `.../raw`.

The example sampling is the **Balanced** preset (18 s / 6 frames / overlap 0 /
`object_detection`), the UI's default. Saved defaults live at
`GET /manager/app/settings` and presets (built-in Faster, Balanced, Detailed plus
saved ones) at `GET /manager/app/settings/presets`. When the request omits
them, the server applies the saved `frameOverlap`, `evamPipeline`, prompts,
`produceFinalSummary`, and `audioUseFullTranscriptSummary`; `chunkDuration`
and `samplingFrame` must still be sent.

## Polling the state

`GET /manager/summary/{stateId}` status fields (`chunkingStatus`,
`videoChunkingStatus`, `videoSummaryStatus`, `audioTranscriptSummaryStatus`)
take `na`, `queued`, `ready`, `inProgress`, `complete`, or `error`;
`frameSummaryStatus` counts frame summaries per status. Also returned:
`queuePosition` (1-based ingestion queue place while `queued`, else `null`),
`lastError` (why a step failed, else `null`), and `createdAt`.

Done when `videoSummaryStatus == "complete"` (`summary` streams in before
that, so non-empty text alone may be partial). Stop and report `lastError` when
`videoSummaryStatus` or `chunkingStatus` is `error`.

## Validation gotchas (return 400)

- Missing `title` → "Title is required".
- `multiFrame` set but `multiFrame != frameOverlap + samplingFrame` →
  "Multi frame mismatch". (If `multiFrame` is omitted the server computes it.)
- `multiFrame` greater than the configured max batch size → "Current Maximum
  Supported Batch Size is N".
- `evam.evamPipeline` other than `object_detection` / `video_ingestion` →
  "Unknown EVAM pipeline". (If it is omitted the saved setting is used.)

## Picking audio models

The 2026.x `audio-analyzer` serves a single model per instance, set at deploy
time via `ASR_MODEL` (default `whisper-base`; one of
`whisper-{tiny,base,small,medium,large}`). Per-request `audioModel` selection is
not supported — change the model by redeploying with a different `ASR_MODEL`.
