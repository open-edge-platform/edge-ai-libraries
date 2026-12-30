---
name: vss-summarize-video
description: Summarize a video through the VSS Pipeline Manager - start a summary pipeline with POST /summary (full required body), poll GET /summary/{stateId} until complete, then return the summary via GET /summary/{stateId}/raw. Use when the user says "summarize this video", "create a summary", "what happens in this video" (on an ingested video), or wants to run/inspect the summarization pipeline. Requires a summary-capable deployment (summary, dual, or unified).
license: Apache-2.0
metadata:
  version: "1.0.0"
  tags: "vss operational summarization"
---

<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# VSS Summarize

Run the summarization pipeline via the Pipeline Manager. Call the documented
API yourself and report only observed responses. Endpoints use the nginx
`/manager` prefix. When the `vss_*` MCP tools are connected,
`vss_summarize_video` covers the same work; this skill is the REST route.

Set `HOST=http://${HOST_IP:-localhost}:${APP_HOST_PORT:-12345}`.

## Answer contract when VSS is not reachable

The user may be away from the deployment, `$HOST` may refuse connections, or a
live precondition may fail (for example, summary mode is disabled or the named
video is absent). In any of those cases **do not stall and do not invent
responses.** Report the observed blocker, then answer with the complete exact
call sequence the user can run after fixing it: full endpoint paths, request
bodies / form fields, the field each step carries over from the previous
response, and the condition that says a step is finished. Do not abbreviate or
omit the requested summary flow merely because it could not be executed. State
plainly which commands were not executed. Never end the answer by asking
whether to run them.

## Environment setup (run first)

This skill drives the Video Search & Summarization app through its real source
files, so the VSS application must be present and you must run commands from its
app root. **Do this before anything else**, and it works whether or not the VSS
source is already in your workspace.

Run the bundled bootstrap. It resolves the app root in this order and prints it
as the only line on stdout:

1. **Walk up from the current directory** looking for a VSS app root - a
   directory carrying all three markers `Makefile`, `docker/`, and
   `pipeline-manager/`.
2. **Ask git for the enclosing repository** (`git rev-parse --show-toplevel`) and
   check whether it holds `sample-applications/video-search-and-summarization`,
   or is itself a VSS app root. This is what makes your own clone - or a fork -
   work unchanged.
3. **Reuse a checkout a previous bootstrap already placed** in
   `${XDG_CACHE_HOME:-$HOME/.cache}/vss-src/edge-ai-libraries`.

If any of those hit, that checkout is **reused and NO clone is performed**. Only
when all three miss does it clone - and then only a **shallow (`--depth 1`),
single-branch, sparse** checkout of just
`sample-applications/video-search-and-summarization` from `main`:

```bash
# SKILL_DIR is THIS skill's own directory (shown to you when the skill loads);
# in-repo it is .github/skills/vss-summarize-video. Works the same if the skill is installed standalone.
SKILL_DIR=".github/skills/vss-summarize-video"
APP_ROOT="$(bash "$SKILL_DIR/scripts/vss-bootstrap.sh")"
cd "$APP_ROOT"
```

Every command below assumes the working directory is this `APP_ROOT`. To pull
from a fork/branch or reuse a specific checkout dir, override `VSS_REPO_URL`,
`VSS_REPO_BRANCH`, or `VSS_CLONE_DIR` before running it. The bootstrap refuses
to overwrite an existing non-VSS clone destination.

## Preconditions

1. Backend healthy and summary enabled - probe first; if not, use the installed
   `vss-troubleshoot` or `vss-deploy` skill by name:
   ```bash
   curl -sf "$HOST/manager/health" >/dev/null && \
   curl -s "$HOST/manager/app/features" | jq -e '(.summary // .) == "FEATURE_ON"'
   ```
2. A `videoId` to summarize - upload one with `POST /manager/videos` (multipart,
   field `video`, optional `name` - trimmed, defaults to the original filename),
   which returns `{ "videoId": "…" }`. Or list existing - note the response is
   an **object** `{ "videos": [...] }`, **not a bare array**; `name` is the
   human-readable name (the stored file is in `dataStore.fileName`):
   ```bash
   curl -s -X POST "$HOST/manager/videos" -F "video=@/path/to/clip.mp4" -F "name=Loading dock" | jq .
   curl -s "$HOST/manager/videos" | jq '.videos[] | {videoId, name, file: .dataStore.fileName}'
   ```

## 1. Start the summary pipeline

`POST /manager/summary`. `title`, `sampling.chunkDuration`, and
`sampling.samplingFrame` are **required** (missing `title` returns 400);
`sampling.frameOverlap`, `sampling.multiFrame`, and `evam.evamPipeline` are
optional (an omitted pipeline uses the saved setting; an unknown one returns
400). See
[`references/summary-request.md`](./references/summary-request.md) for the full
schema, prompt overrides, and audio options.

Minimal valid request:
```bash
curl -s -X POST "$HOST/manager/summary" \
  -H 'Content-Type: application/json' \
  -d '{
    "title": "Loading dock review",
    "videoId": "<VIDEO_ID>",
    "sampling": { "chunkDuration": 18, "samplingFrame": 6, "frameOverlap": 0, "multiFrame": 6 },
    "evam": { "evamPipeline": "object_detection" },
    "produceFinalSummary": true
  }' | jq .
# → { "summaryPipelineId": "<STATE_ID>" }
```

> **Sampling constraint:** if `multiFrame` is sent, the Pipeline Manager enforces
> `multiFrame == frameOverlap + samplingFrame` (mismatch → 400 "Multi frame
> mismatch"); if omitted it is derived as `frameOverlap + samplingFrame`. An
> omitted `frameOverlap` falls back to the saved `/manager/app/settings` value,
> then the env default; an explicit `0` always wins.
> `evamPipeline` is one of `object_detection` | `video_ingestion`.
>
> The values above are the **Balanced** preset (18 s chunks / 6 frames /
> overlap 0 / `object_detection`), which is the UI's default "New summary"
> setting. Saved defaults and presets (built-in Faster / Balanced / Detailed plus
> custom ones) are at `GET /manager/app/settings` and
> `GET /manager/app/settings/presets`; the UI form starts from them, but
> `POST /summary` still needs `chunkDuration`/`samplingFrame` in the body.

To summarize only part of a clip, add the optional `sampling.videoStart` and
`sampling.videoEnd` (seconds) - e.g. the first ten minutes is
`"videoStart": 0, "videoEnd": 600`.

### One-pass alternative: `POST /manager/summary/video`

To summarize a video in one pass with a single call - upload, run and result
together - use `POST /manager/summary/video` instead of steps 1-3. It uses the
VLM's video modality, sending each chunk as one short video, so it needs a VLM server with video
input (OVMS 2026.5 or later); a rejection comes back with the server's status
and message. Send the file (multipart `video`) or a `videoId` (JSON); every
other field is optional (`chunkDuration` 2-60, default 30; `samplingFrame`
default 16, at most `PM_VLM_VIDEO_MAX_FRAMES`; `frameWidth` 160-800, default
480; `evamPipeline`, prompts, `includeAudio`, `audioModel`). With `?wait=true`
the response holds `summary` and per-chunk `segments` (202 with
`status: inProgress` on timeout); without it, poll as in step 2. The run is a
normal summary state. Parameter effects are in the API reference
("Summarizing a Video in One Call").

```bash
curl -s -X POST "$HOST/manager/summary/video?wait=true" \
  -F "video=@/path/to/clip.mp4" -F chunkDuration=10 -F samplingFrame=8 | jq .
```

### Cross-check a segment: `POST /manager/summary/{stateId}/verify`

To check a caption of a finished summary, ask the VLM again about the same
segment, from the frames the run stored (no re-ingestion; nothing is stored).
Segments overlapping `startSeconds`-`endSeconds` are verified (at most 10;
a segment that only touches an end is not). `mode` is `video` (default, one
short video per segment) or `image`; `framePrompt` replaces the run's prompt;
`includeTranscript` / `includeDetectedObjects` default to `true`. The response
lists `originalSummary` next to `verificationSummary` per segment. Details and
errors are in the API reference ("Cross-checking Summary Segments").

```bash
curl -s -X POST "$HOST/manager/summary/$STATE_ID/verify" \
  -H 'Content-Type: application/json' \
  -d '{ "startSeconds": 5, "endSeconds": 10, "mode": "image" }' | jq .
```

## 2. Poll until complete

The returned `summaryPipelineId` is the `stateId`. **`GET /manager/summary/{stateId}`
has no top-level `status`/`progress` field** (only `/raw` does) - progress lives in
per-stage fields:
```bash
STATE_ID=<STATE_ID>
curl -s "$HOST/manager/summary/$STATE_ID" | jq '{
  chunking: .chunkingStatus,         # "queued" → "inProgress" → "complete" (or "error")
  queue:    .queuePosition,          # 1-based ingestion queue slot while "queued", else null
  frames:   .frameSummaryStatus,     # COUNTS object: {na, queued, ready, inProgress, complete, error}
  video:    .videoSummaryStatus,     # "na" → "inProgress" → "complete" (or "error")  ← real done signal
  audio:    .audioTranscriptSummaryStatus,
  error:    .lastError,              # reason when a step is in "error", else null
  summary_len: (.summary | length)
}'
```

Status values: `na`, `queued` (waiting for an ingestion slot), `ready`,
`inProgress`, `complete`, `error` (failed after retries - terminal).

> **⚠️ Completion is `videoSummaryStatus == "complete"`, NOT `summary` being
> non-empty.** The final `summary` text is **streamed in incrementally** while
> `videoSummaryStatus` is still `"inProgress"`, so polling on "summary length > 0"
> returns a **truncated, mid-sentence** result. Always gate on `videoSummaryStatus`. With
> `produceFinalSummary: false` there is no final stage - gate on
> `frameSummaryStatus.inProgress == 0` instead.

```bash
while :; do
  S=$(curl -s "$HOST/manager/summary/$STATE_ID")
  echo "$S" | jq -e '.videoSummaryStatus == "complete"' >/dev/null && break
  if echo "$S" | jq -e '.videoSummaryStatus == "error" or .chunkingStatus == "error"' >/dev/null; then
    echo "summary failed: $(echo "$S" | jq -r '.lastError')"; break
  fi
  sleep 10
done
```
On `error`, stop polling and report `lastError` - the pipeline will not resume.
Summarization is slow (VLM per-chunk + LLM map-reduce) - minutes, not seconds.

## 3. Retrieve the summary

```bash
curl -s "$HOST/manager/summary/$STATE_ID" | jq -r '.summary'   # final map-reduced summary
# Per-chunk captions live in .frameSummaries[] (each: frameKey, status, summary).
# NOT in .chunks[] - those only carry {chunkId, duration, audioTranscripts}:
curl -s "$HOST/manager/summary/$STATE_ID" | jq -r '.frameSummaries[] | "[\(.frameKey)] \(.summary)"'
curl -s "$HOST/manager/summary/$STATE_ID/raw" | jq .   # everything (audio, frames, status, …)
```
Present the final summary text; offer the per-chunk detail if useful. Audio with
no speech yields an `audioTranscriptSummary` that says so - not an error.

## Final answer audit trail

Tool arguments may not be visible to the user or evaluator. The final answer
must therefore report the bootstrap result: the resolved `APP_ROOT`, whether an
existing checkout was reused without cloning, and that commands ran after
changing to that app root. Also state that a total bootstrap miss falls back to
a shallow (`--depth 1`), single-branch, sparse checkout of only the VSS app from
`main`. Report the observed `/manager/health` and summary feature values.

For the summary workflow, name every public Manager operation used (method and
`/manager/...` path), the important request fields, the observed response, and
the carry-over from `summaryPipelineId` to `STATE_ID`. When a precondition blocks
execution, clearly separate observed probes from unexecuted commands and still
show the exact valid request, completion condition, and retrieval step without
inventing ids or summary content.

## Manage

```bash
curl -s "$HOST/manager/summary" | jq '.[] | {stateId, title}'   # list all
curl -s -X DELETE "$HOST/manager/summary/$STATE_ID"             # delete one
```
