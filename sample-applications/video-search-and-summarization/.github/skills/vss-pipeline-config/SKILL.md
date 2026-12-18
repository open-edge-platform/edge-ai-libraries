---
name: vss-pipeline-config
description: Use this skill for the video-search-and-summarization sample app whenever a developer wants to tune the summarization pipeline, improve summary quality, or diagnose why a video is too slow to process. Trigger especially for requests to change frames per chunk, adjust chunk duration, turn audio transcript on/off, tune frame sampling or multi-frame settings, or explain latency/compute/quality trade-offs in VSS.
---

# VSS pipeline configuration knobs

Use this skill when helping developers tune the Video Search & Summarization (VSS) sample application's summarization pipeline. Ground every answer in the current repository: if code changed, re-open the cited files before giving final guidance. For a full tabular reference, read `references/parameter-reference.md`.

## Environment setup (run first)

This skill drives the Video Search & Summarization app through its real source
files, so the VSS application must be present and you must run commands from its
app root. **Do this before anything else**, and it works whether or not the VSS
source is already in your workspace.

Run the bundled bootstrap. It first tries to find an existing VSS checkout -
walking up from the current directory and inspecting the enclosing git repo - and
reuses it **without ever re-cloning**. Only when no checkout is found does it do a
shallow, single-branch, sparse checkout of just
`sample-applications/video-search-and-summarization` from `main`. It prints the
resolved app root on stdout:

```bash
# SKILL_DIR is THIS skill's own directory (shown to you when the skill loads);
# in-repo it is .github/skills/vss-pipeline-config. Works the same if the skill is installed standalone.
SKILL_DIR=".github/skills/vss-pipeline-config"
APP_ROOT="$(bash "$SKILL_DIR/scripts/vss-bootstrap.sh")"
cd "$APP_ROOT"
```

Every command below assumes the working directory is this `APP_ROOT`. To pull
from a fork/branch or reuse a specific checkout dir, override `VSS_REPO_URL`,
`VSS_REPO_BRANCH`, or `VSS_CLONE_DIR` before running it.

## Mental model

The summarization path is:

1. The UI's "New summary" dialog (seeded from the saved Settings defaults/presets) builds `SummaryPipelineDTO` and POSTs it to `POST /summary`.
2. Pipeline manager stores `reqBody.sampling` as `state.userInputs` and validates/derives `state.systemConfig` (saved `/app/settings` overrides on top of env defaults, then request values).
3. EVAM/video ingestion receives `parameters.frame = samplingFrame` and `parameters.chunk_duration = chunkDuration`.
4. `ChunkingService` groups returned frames into VLM captioning calls using `samplingFrame`, `frameOverlap`, and `multiFrame`.
5. Optional audio transcription adds time-matched transcript snippets to chunk VLM prompts; optional full-transcript summary adds a condensed audio summary to the final LLM map-reduce prompt.

Key code paths:
- API DTO: `pipeline-manager/src/summary/models/summary-pipeline.model.ts`
- API validation/default merge: `pipeline-manager/src/summary/controllers/summary.controller.ts`
- Server defaults/env: `pipeline-manager/src/config/configuration.ts`, `pipeline-manager/src/video-upload/services/app-config.service.ts`
- Saved defaults, limits, presets (`/app/settings`): `pipeline-manager/src/settings/services/settings.service.ts`, routes in `pipeline-manager/src/app.controller.ts`
- EVAM request: `pipeline-manager/src/evam/services/evam.service.ts`
- VLM batching/audio transcript use: `pipeline-manager/src/state-manager/queues/chunking.service.ts`
- Audio/full transcript summary: `pipeline-manager/src/state-manager/queues/audio-queue.service.ts`, `pipeline-manager/src/state-manager/queues/summary-queue.service.ts`
- UI fields: "New summary" dialog `ui/react/src/components/VideoActions/SummarizeModal.tsx` → `VideoSummarizeFlow.tsx`; saved defaults/presets editor `ui/react/src/components/Settings/SettingsPage.tsx`

## Core knobs

### Chunk duration

- **User-facing name:** `Chunk duration (s)` in the New summary dialog and Settings page.
- **API field:** `sampling.chunkDuration` in `SummaryPipelineDTO`.
- **Where to set:** New summary dialog `IntField id='chunkDuration'`; saved default on the Settings page (`PUT /app/settings`); direct API request body; CLI YAML may use `chunkDuration`.
- **Default:** dialog starts from the saved Settings default (factory `18`, the Balanced preset); API requires the field and does not add an API default.
- **Range in code:** saved settings and the dialog enforce `2..600` (`SettingsService.limits()`); `POST /summary` itself does not range-check it. Use practical values based on content: short events ~5-15s, long lectures/presentations ~30-60s.
- **What it does:** Sent to EVAM as `parameters.chunk_duration`; also maps frame IDs back to transcript/search time windows.
- **Trade-off:** Shorter chunks improve temporal precision and reduce the amount of unrelated context per caption, but create more chunks and more downstream work. Longer chunks reduce orchestration overhead, but each caption covers a broader time span, so brief events and transcript alignment can be diluted.

### Frames per chunk / frame sampling

- **User-facing name:** `Frames per chunk`.
- **API field:** `sampling.samplingFrame`.
- **Where to set:** New summary dialog `IntField id='sampleFrame'`; saved default on the Settings page; direct API request body; CLI YAML may use `samplingFrame`.
- **Default:** dialog starts from the saved Settings default (factory `6`, the Balanced preset); API requires the field.
- **Range in code:** saved settings and the dialog enforce `2..multiFrame` and `samplingFrame + frameOverlap <= multiFrame`. `POST /summary` only checks it against `sampling.multiFrame` when that is sent (see below).
- **What it does:** Sent to EVAM as `parameters.frame`; used by `ChunkingService` as the number of frames per chunk when grouping frames and aligning audio transcript snippets.
- **Trade-off:** More sampled frames give the VLM more visual evidence and improve chances of capturing short actions. Cost grows roughly with the number of images captioned: more frames increase ingestion output, VLM payload size, queue pressure, and latency.

### Frame overlap

- **User-facing name:** `Frame overlap` under "Sampling & ingestion".
- **API field:** `sampling.frameOverlap` (optional).
- **Where to set:** New summary dialog `IntField id='overrideMultiFrame'` despite the misleading id; saved default on the Settings page; direct API request body.
- **Default:** saved Settings value, else `openai.vlmCaptioning.frameOverlap` (`0`). An omitted API value uses that default; an explicit `0` always wins.
- **Range in code:** saved settings enforce `0..multiFrame-1` and `samplingFrame + frameOverlap <= multiFrame`; the dialog enforces the sum. Effective safe range is `0..(multiFrame - samplingFrame)`.
- **What it does:** `ChunkingService` uses it to slide VLM frame windows: `windowLength = multiFrame - frameOverlap`; overlapping frames are repeated across adjacent VLM captioning calls.
- **Trade-off:** Overlap reduces boundary misses when an event spans two frame groups. It also duplicates frames in VLM calls, so latency and token/image cost increase.

### Multi-frame factor / batch size

- **User-facing name:** `Multi-frame batch` (read-only `used / max` in the dialog and Settings page).
- **API field:** `sampling.multiFrame` (optional).
- **Where to set:** Not typed in the UI; the dialog shows `sampleFrame + frameOverlap` against the max and sends it. The maximum comes from pipeline-manager env `MULTI_FRAME_COUNT`, passed from compose variable `PM_MULTI_FRAME_COUNT` or Helm `pipelinemanager.env.MULTI_FRAME_COUNT`.
- **Default:** server max is `MULTI_FRAME_COUNT ?? 12`; `scripts/deploy.sh` defaults `PM_MULTI_FRAME_COUNT=12`, lowered to `6` when unset and the OVMS VLM is not on CPU (benchmarks on an Arc iGPU showed more frames per request only add latency there). Helm values also default to `12`, with some OVMS accelerator paths overriding to `6`.
- **Range in code:** validated only when sent: the request value must be `<= systemConfig.multiFrame` and exactly equal to `frameOverlap + samplingFrame`, otherwise `POST /summary` returns 400. When omitted, the server derives `frameOverlap + samplingFrame` without a max check, so keep the sum within `MULTI_FRAME_COUNT` yourself.
- **What it does:** Caps how many images are sent to one VLM captioning request. `ChunkingService` slices frames into groups up to this size.
- **Trade-off:** Larger batches give the VLM broader temporal context per caption and can reduce the number of captioning calls when overlap is used. They also create heavier multimodal requests and may exceed model/backend limits; smaller batches are safer and lower per-call latency but provide less cross-frame context.

### Audio transcription on/off

- **User-facing names:** `Transcribe audio`, `Audio Models`, and `Use full transcript for audio summary` (dialog "Audio" section); `Produce a final summary` toggle.
- **API fields:** include `audio.audioModel` to enable transcription; set `audio.useFullTranscriptSummary` to control whether the complete transcript is summarized and injected into the final video summary.
- **Where to set:** New summary dialog Audio switches/select; saved defaults (`audioEnabled`, `audioUseFullTranscriptSummary`) on the Settings page; direct API `audio` object; default for full-transcript summarization via env `AUDIO_USE_FULL_TRANSCRIPT_SUMMARY` (`PM_AUDIO_USE_FULL_TRANSCRIPT_SUMMARY` in compose/setup, `pipelinemanager.env.AUDIO_USE_FULL_TRANSCRIPT_SUMMARY` in Helm).
- **Defaults:** dialog seeds `audio` from the saved `audioEnabled` setting (factory `true`) and shows the section only when audio models are available; selected model defaults to `systemConfig.meta.defaultAudioModel`. `useFullTranscriptSummary` default comes from `AUDIO_USE_FULL_TRANSCRIPT_SUMMARY ?? 'true'`. `produceFinalSummary=false` forces UI to send `useFullTranscriptSummary: false`.
- **Range:** booleans for the toggles; `audioModel` must be one of the audio service models returned through `GET /app/config` metadata.
- **What it does:** If `audioModel` is present, `PipelineService` emits `AUDIO_TRIGGERED`, `AudioQueueService` posts a Whisper transcription request, and `ChunkingService` injects time-matched transcript snippets into frame caption prompts. If `useFullTranscriptSummary` is true, `SummaryQueueService` first summarizes the complete transcript and injects it through `%audio_summary%` in the final summary prompt.
- **Trade-off:** Audio improves quality for narrated/dialogue-heavy videos and helps explain visual ambiguity. It adds Whisper latency plus, when full-transcript summary is enabled, an extra LLM map-reduce pass before the final video summary.

## Saved defaults and presets

- `GET /app/settings` returns `values`, `factory`, `overrides`, `updatedAt`, and `limits` (`multiFrame`, `chunkDurationMin` 2, `chunkDurationMax` 600, `samplingFrameMin` 2, `searchMaxResultsMax` 20, `promptMaxLength` 20000). `PUT /app/settings` replaces the overrides (validated against those limits; values equal to the factory are not stored); `DELETE /app/settings` restores deployment defaults.
- `GET/POST /app/settings/presets`, `DELETE /app/settings/presets/{id}`: built-in **Faster** (30 s / 5 frames / `video_ingestion`), **Balanced** (18 s / 6 frames / overlap 0 / `object_detection`, the factory default) and **Detailed** (6 s / 6 frames) plus up to 50 saved presets. Built-ins are clamped to the deployment's `multiFrame`.
- These change deployment-wide defaults for new runs: the dialog starts from them, and the server applies saved `frameOverlap`, prompts, `produceFinalSummary`, and `audioUseFullTranscriptSummary` when a request omits them. The UI edits them on the Settings page (`SettingsPage.tsx`).

## Server throughput limits

From `pipeline-manager/src/config/configuration.ts` (global, shared by all summaries): `VLM_CONCURRENT` (default 4) caption requests, `LLM_CONCURRENT` (default 2) summary requests, `MAX_CONTEXT_LENGTH` (default 90000) LLM context, `INGEST_CONCURRENT` (2), `INFERENCE_MAX_RETRIES` (3), `QUEUE_POLICY` (`fair`|`fifo`). Malformed integer values (or an unknown `QUEUE_POLICY`) fail Pipeline Manager startup rather than silently disabling a limit.

## How to answer tuning questions

1. Identify whether the developer is using the UI, REST API, compose/setup, Helm, or CLI.
2. Name the exact field/env var they should change and where it is consumed.
3. Explain the expected direction of impact:
   - Faster/lower cost: increase `chunkDuration`, decrease `samplingFrame`, keep `frameOverlap=0`, lower `PM_MULTI_FRAME_COUNT` if backend struggles, disable audio/full transcript summary when audio is irrelevant.
   - Better quality: decrease `chunkDuration` for short events, increase `samplingFrame`, add small `frameOverlap`, enable audio for speech-heavy videos, keep final summary enabled.
4. Warn about the backend invariant: when sent, `sampling.multiFrame` must equal `sampling.frameOverlap + sampling.samplingFrame` and must not exceed the configured maximum `MULTI_FRAME_COUNT`; when omitted it is derived from those two.
5. For exact defaults/ranges, cite `references/parameter-reference.md` and the source files above.
