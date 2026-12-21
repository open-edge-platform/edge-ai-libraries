<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# API Reference

<!--hide_directive```{eval-rst}
.. swagger-plugin:: _assets/vss-api.yaml
```hide_directive-->

The Video Search and Summarization application exposes REST APIs through several microservices. The full OpenAPI specification for the Pipeline Manager is available in [`_assets/vss-api.yaml`](_assets/vss-api.yaml).

## Interactive API Documentation

Each service listed below auto-generates an interactive API explorer (powered by [Swagger UI](https://swagger.io/tools/swagger-ui/) via FastAPI / NestJS) where you can browse endpoints, inspect request/response schemas, and execute live requests directly from the browser using **Try it out**.

> **Prerequisite:** The application must be running (via `make deploy-summary`, `make deploy-search`, `make deploy-dual`, or `make deploy-unified`).

| Service | URL | Availability |
| ------- | --- | ------------ |
| **Pipeline Manager** | `http://<HOST_IP>:<APP_HOST_PORT>/manager/docs` | All modes |
| **Video Search** | `http://<HOST_IP>:<VS_HOST_PORT>/docs` | `Search`, `Dual UI`, `Unified UI` |
| **Data Prep** | `http://<HOST_IP>:<MM_DATAPREP_HOST_PORT>/docs` | `Search`, `Dual UI`, `Unified UI` |
| **Multimodal Embedding Serving** | `http://<HOST_IP>:<EMBEDDING_SERVER_PORT>/docs` | `Search`, `Dual UI`, `Unified UI` |

With default ports, the URLs are:

```bash
# Pipeline Manager — video upload, search, summarization, health, config
http://<HOST_IP>:12345/manager/docs

# Video Search — query the video index
http://<HOST_IP>:7890/docs

# Data Prep — data ingestion and frame processing
http://<HOST_IP>:6016/docs

# Multimodal Embedding Serving — embedding generation
http://<HOST_IP>:9777/docs
```

Replace `<HOST_IP>` with the IP address or hostname of the machine running the application.

## Pipeline Manager API Overview

The Pipeline Manager is the primary API for interacting with the application. Its endpoints are organized into the following groups:

| Category | Endpoints | Description |
| -------- | --------- | ----------- |
| **Health** | `GET /health` | Service health status |
| **App** | `GET /app/config`, `GET /app/features`, `GET /app/models`, `GET /app/settings`, `PUT /app/settings`, `DELETE /app/settings`, `GET /app/settings/presets`, `POST /app/settings/presets`, `DELETE /app/settings/presets/{presetId}` | System configuration, feature flags, deployed models (read-only), saved defaults for new runs and summary presets. `GET /app/config` reflects the saved settings. |
| **Pipeline** | `GET /pipeline/frames`, `GET /pipeline/evam` | Frame and EVAM pipeline status |
| **Audio** | `GET /audio/models` | Available audio transcription models |
| **Tags** | `GET /tags`, `DELETE /tags/{tag}` | Tag list for upload and search filters; delete takes a tag name from `GET /tags` (URL-encoded) |
| **Video** | `POST /videos`, `GET /videos`, `GET /videos/{videoId}`, `PATCH /videos/{videoId}`, `DELETE /videos/{videoId}`, `POST /videos/{videoId}/copy`, `POST /videos/search-embeddings/{videoId}`, `POST /videos/search-embeddings-batch`, `GET /videos/search-embeddings-jobs/{jobId}` | Video upload, listing, editing, deletion and embedding creation (single or batch) |
| **Search** | `POST /search`, `GET /search`, `POST /search/query`, `GET /search/{queryId}`, `DELETE /search/{queryId}`, `POST /search/{queryId}/refetch`, `PATCH /search/{queryId}/watch`, `GET /search/watched`, `GET /search/refresh-config`, `GET /search/config`, `POST /search/images`, `DELETE /search/images/{imageId}` | Search query management and execution; query-image upload for search-by-image. `GET /search/refresh-config` returns the effective auto-refresh settings applied to watched queries; `GET /search/config` returns search defaults such as `minPeakScoreDefault`. |
| **Frames** | `GET /frames` | One stored frame (whole, or cropped to a detected object) located by a search hit's `best_frame_info`; raw JPEG, or base64 JSON with `format=json` (search deployments only) |
| **Live Streams** | `POST /streams`, `POST /streams/batch`, `GET /streams`, `GET /streams/{streamId}`, `PATCH /streams/{streamId}`, `DELETE /streams/{streamId}`, `DELETE /streams` | RTSP camera registration and lifecycle (search deployments only) |
| **Summary** | `POST /summary`, `POST /summary/video`, `GET /summary`, `GET /summary/ui`, `GET /summary/{stateId}`, `GET /summary/{stateId}/raw`, `POST /summary/{stateId}/verify`, `DELETE /summary/{stateId}` | Video summarization pipeline; `POST /summary/video` summarizes a video in one pass with a single call; `POST /summary/{stateId}/verify` cross-checks segments of a finished summary |

> [!NOTE]
> The **Live Streams** and **Frames** endpoints are a thin pass-through to the
> Multimodal DataPrep service. They are available only when
> `SEARCH_DATAPREP_ENDPOINT` (or `STREAMS_DATAPREP_ENDPOINT`) is configured,
> which is the case in `Search` and `Dual UI` deployments. In `Summary`
> deployments these routes return an error explaining that the feature is
> not configured.

> [!NOTE]
> When accessing the Pipeline Manager through nginx, all paths are prefixed with `/manager/` (for example, `GET /manager/health`).

For full request/response schemas, refer to the interactive docs or the OpenAPI spec.

## Settings and Presets

`/app/settings` holds deployment-wide defaults for new summary and search
runs. `GET /app/settings` returns `values` (the effective defaults),
`factory` (from the environment and prompt templates), `overrides` (only the
saved values that differ from `factory`), `updatedAt` and `limits`.

| Key | Type and limits | Applied by |
| --- | --------------- | ---------- |
| `chunkDuration` | integer, 2 to 600 seconds | UI default for new summaries |
| `samplingFrame` | integer, 2 to `limits.multiFrame` | UI default for new summaries |
| `frameOverlap` | integer, 0 to `limits.multiFrame - 1` | `POST /summary` when `sampling.frameOverlap` is omitted |
| `evamPipeline` | `object_detection` or `video_ingestion` | `POST /summary` when `evam.evamPipeline` is omitted; `GET /app/config` and the UI |
| `produceFinalSummary`, `audioUseFullTranscriptSummary` | boolean | `POST /summary` when omitted |
| `audioEnabled` | boolean | UI default for new summaries |
| `framePrompt`, `summaryMapPrompt`, `summaryReducePrompt`, `summarySinglePrompt`, `audioSummaryMapPrompt`, `audioSummaryReducePrompt`, `audioSummarySinglePrompt` | non-empty text, at most 20000 characters | `POST /summary` when the prompt is omitted or empty |
| `searchMaxResults` | integer, 1 to 20 | UI default |
| `searchMinPeakScore` | number, 0 to 1 | Searches that set no `minPeakScore`; `GET /search/config` |
| `searchAutoRefresh` | boolean | Watched-query auto refresh; `GET /search/refresh-config` |

- `samplingFrame + frameOverlap` must not exceed `limits.multiFrame`
  (`MULTI_FRAME_COUNT`, or 12 when that is not a positive integer).
- `PUT /app/settings` replaces all overrides. Send every value to keep:
  omitted keys revert to the factory default. Unknown keys, wrong types and
  out-of-range values return `400`.
- `DELETE /app/settings` clears all overrides.
- `GET /app/config` returns the summary defaults with the saved settings
  applied. In `POST /summary`, an omitted prompt, `sampling.frameOverlap`,
  `evam.evamPipeline`, `produceFinalSummary` or
  `audio.useFullTranscriptSummary` falls back to the saved setting, then to
  the deployment default. `sampling.multiFrame` is
  optional and defaults to `samplingFrame + frameOverlap`.

```bash
curl -s -X PUT "$BASE/app/settings" -H 'Content-Type: application/json' \
  -d '{"frameOverlap": 2, "searchMinPeakScore": 0.2}'
```

`GET /app/settings/presets` lists the built-in presets, then saved custom
presets. Each preset sets `chunkDuration`, `samplingFrame`, `frameOverlap`
and `evamPipeline`:

| ID | Name | `chunkDuration` | `samplingFrame` | `frameOverlap` | `evamPipeline` |
| -- | ---- | --------------- | --------------- | -------------- | -------------- |
| `builtin-faster` | Faster | 30 | 5 | 0 | `video_ingestion` |
| `builtin-balanced` | Balanced | 18 | 6 | 0 | `object_detection` |
| `builtin-detail` | Detailed | 6 | 6 | 0 | `object_detection` |

Built-in `samplingFrame` is clamped so `samplingFrame + frameOverlap` fits the
deployment's `multiFrame`. `POST /app/settings/presets` saves a custom preset
(`201`); all five fields (`name` plus the four values) are required and
validated with the settings limits. The name is trimmed, 1 to 60 characters,
and must not match an existing preset name (case insensitive, built-ins
included). At most 50 custom presets can be saved.
`DELETE /app/settings/presets/{presetId}` returns `204`, `400` for a built-in
preset and `404` for an unknown ID.

`GET /app/models` lists the models the deployment runs, as
`{ "role", "model", "device" }` entries: `captioning`, `summarization` and
`detection` in summary deployments, `embedding` in search deployments.

## Video Embedding Status

Each video returned by `GET /videos` and `GET /videos/{videoId}` records which
search index it has been embedded into. These flags apply to **uploaded videos
only**; live RTSP cameras have no video record, and their ingestion progress is
reported by `GET /streams`. `stats.embeddings_created` is the lifetime total;
`stats.embeddings_retained` is the current searchable count after retention.

| Field | Set by | Meaning |
| ----- | ------ | ------- |
| `searchEmbeddings` | `POST /videos/search-embeddings/{videoId}` and `POST /videos/search-embeddings-batch` | `true` once frame embeddings were created (`Search`, `Dual UI`); `false` if DataPrep rejected the request or the batch item failed |
| `textEmbeddings` | Summary pipeline, when search is enabled (`Unified UI`, `Dual UI`) | `true` once at least one chunk caption was embedded |

`null` means no outcome has been recorded, either because embedding was never
requested or because the video was embedded before this status was tracked. A
`true` flag is never reset by a later failed attempt, and a timed-out request
leaves the flag unchanged because DataPrep may still complete it. Batch jobs are
followed by Pipeline Manager until they finish, so their result is recorded even
if no client polls `GET /videos/search-embeddings-jobs/{jobId}`.

## Re-adding an Existing Video

`POST /videos/{videoId}/copy` adds an already-uploaded video again as a new,
independent video, exactly as if its file were uploaded again. The stored file
is copied inside the object store to a new `videoId`, and a new record with the
same name is created. The response is `{ "videoId": "<new id>" }`.

- Tags are the source video's tags plus any passed in the optional `tags` body
  field (comma-separated).
- Embeddings, embedding status and summaries are not copied. Call
  `POST /videos/search-embeddings/{videoId}` (or the batch endpoint) with the
  new ID to index it.
- The source video is not changed.
- Each copy is indexed and ranked separately, so a query can return the same
  moment once per copy.
- With `MM_DATAPREP_ALLOW_DUPLICATE_UPLOADS=false`, embedding a copy is
  rejected with `409` and the copy is removed, the same as a content-identical
  upload.

The UI uses this when you pick videos from **recent uploads** in the search
upload dialog. Calling `POST /videos/search-embeddings/{videoId}` on a video
that is already indexed adds a second set of embeddings under the same ID
instead.

## Editing and Deleting Videos

`PATCH /videos/{videoId}` renames a video and/or replaces its tags:

```json
{ "name": "Loading dock - morning", "tags": ["outdoor", "daytime"] }
```

- Send at least one of `name` and `tags`. Other fields are rejected with `400`.
- `tags` replaces the whole list; send `[]` to clear it. Tags are trimmed and
  de-duplicated.
- In search deployments, changed tags are also written to the video's search
  embeddings (frame and summary text), so tag filters match the new tags
  right away. The response reports how many embeddings changed in
  `updatedEmbeddings`.
- New tags are added to the list returned by `GET /tags`. A tag removed from
  the video leaves that list once no other video and no live stream uses it.
  If the live-stream list cannot be read at that moment, the tag is kept;
  remove it later with `DELETE /tags/{tag}`, passing the URL-encoded name
  from `GET /tags` (`404` if no such tag).
- In search deployments, a tag change returns `409` while the video is being
  indexed or summarized.
- A rename is always allowed. Summaries whose title still matches the old
  name (with or without its file extension) are retitled to the new name;
  custom titles are kept.

`DELETE /videos/{videoId}` removes the stored file, its search embeddings, its
summaries and the video record. Its tags leave the `GET /tags` list unless
another video or a live stream still uses them. It returns `409` while the
video is being indexed or summarized; when summaries are running the response lists their
IDs in `activeSummaryIds`. Delete or wait for those summaries, then retry.

Both endpoints notify connected clients over Socket.IO, so open UIs update
without a reload:

| Event | Payload | Sent when |
| ----- | ------- | --------- |
| `videos:sync` | `{ "videoId": "...", "action": "updated" \| "deleted" }` | A video was edited or deleted |
| `tags:sync` | none | Tags were added to or removed from the `GET /tags` list (uploads, copies, live-stream changes, video edits and deletes, `DELETE /tags/{tag}`) |

## Filtering Search Results by Minimum Peak Score

`POST /search`, `POST /search/query`, `POST /search/{queryId}/refetch` and
`PATCH /search/{queryId}/watch` accept an optional `minPeakScore` (a number from 0 to 1). Frames whose
similarity score is below it are dropped at retrieval, in the Vector Retriever,
before frames are aggregated into segments. Every returned result's peak
(best-frame) score is therefore at least `minPeakScore`, and the
`AGGREGATION_MAX_RESULTS` results returned are the best ones that pass the
filter rather than what remains of an unfiltered top N.

| Value | Behavior |
| ----- | -------- |
| omitted | The query's saved value (refetch and watch), otherwise the default: the saved `searchMinPeakScore` setting (`/app/settings`), falling back to `SEARCH_MIN_PEAK_SCORE` |
| `0` | Filter off (the default) |
| `0` < value ≤ `1` | Only frames scoring at least `value` are ranked; outside `[0, 1]` returns `400` |

A query created with `POST /search` saves the value it ran with. Refetching
with a new `minPeakScore` replaces the saved value, and watched-query refreshes
reuse it, so a watch only ever reports matches above the threshold. To gate a
watch while turning it on, send the threshold with the toggle:
`PATCH /search/{queryId}/watch` with `{"watch": true, "minPeakScore": 0.3}`.
When the value differs from the saved one, it is saved and the query re-runs
in the background, so its stored results match the new threshold straight
away; omit `minPeakScore` to keep the saved value. `GET /search/config` returns `{ "minPeakScoreDefault": <number> }` so
clients can show the current default.

```bash
curl -s -X POST "$BASE/search" -H 'Content-Type: application/json' \
  -d '{"query": "forklift", "minPeakScore": 0.2}'
curl -s -X POST "$BASE/search/<queryId>/refetch" -H 'Content-Type: application/json' \
  -d '{"minPeakScore": 0.3}'
curl -s -X PATCH "$BASE/search/<queryId>/watch" -H 'Content-Type: application/json' \
  -d '{"watch": true, "minPeakScore": 0.3}'
```

> [!NOTE]
> - Scores are compared to the raw similarity the vector database returns,
>   which assumes higher is better (inner product, the VSS default for both
>   VDMS and Milvus).
> - With the filter on, segment scores are computed only from frames that pass
>   it, so the ranking can also change, not only the number of results.
> - A high threshold can return no results. In `Unified UI` mode, the
>   score is a text-to-text similarity over summaries and is distributed
>   differently from frame similarity, so choose the threshold separately.
>   Unified search does not show detection highlights on video tiles.
> - Live-stream hits go through the same path and are filtered the same way.

## Refetch Overrides

`POST /search/{queryId}/refetch` re-runs a saved query. Every body field is
optional; an omitted field keeps the value saved on the query, and a field you
send replaces it, so later refetches and watched-query refreshes reuse it.

| Field | Description |
| ----- | ----------- |
| `timeFilter` | Date filter; `null` searches every video regardless of upload time. |
| `minPeakScore` | Minimum peak score (0 to 1, `0` turns the filter off). |
| `tags` | Tag filter (up to 50 tags, each at most 100 characters). Only videos with at least one listed tag are searched; `[]` searches every video. |

```bash
curl -s -X POST "$BASE/search/<queryId>/refetch" -H 'Content-Type: application/json' \
  -d '{"tags": ["parking"], "timeFilter": null}'
```

## Search Result Timeline Fields

Pipeline Manager adds three top-level fields (siblings of `metadata`) to every
search result it returns, from `GET /search/{queryId}`, `GET /search`,
`POST /search/query` and the `SEARCH_UPDATE` socket event:

| Field | Description |
| ----- | ----------- |
| `observedAt` | ISO-8601 UTC time of the result's best frame. Omitted when it cannot be determined. |
| `timeSource` | `live`: capture time of a live-camera frame (segment epoch from the file name plus the frame offset). `upload`: the video's upload time (`createdAt`) plus the frame offset, not the recording time. |
| `streamId` | The camera's stream id, on live hits only. |

Sort or group by these fields on the client, e.g. newest first or per camera.
They reorder only the returned results (at most `AGGREGATION_MAX_RESULTS`,
ranked by relevance); add a `timeFilter` to cover a specific period.

```bash
curl -s -X POST "$BASE/search/query" -H 'Content-Type: application/json' \
  -d '{"query": "forklift"}' \
  | jq '[.results[].results[] | {observedAt, timeSource, streamId, id: .metadata.video_id}]
        | sort_by(.observedAt) | reverse'
```

## Search by an Uploaded Image

In `Search` and `Dual UI` modes, search-by-image can use an image stored in the
object store instead of inline base64 data (claim-check pattern). This keeps
large image payloads out of search requests and out of agent/MCP tool calls.

1. Upload the image with `POST /search/images` (`multipart/form-data`, field
   `image`). Accepted: `.jpg`/`.jpeg` (`image/jpeg`), `.png` (`image/png`),
   `.webp` (`image/webp`), at most 2 MB. The file content must match its
   extension. The response carries `imageId`, `imageUrl`, and `imagePath`.
   `imageUrl` is the image's externally reachable gateway URL, for example
   `http://<HOST_IP>:12345/datastore/<bucket>/search-images/<imageId>`. It is
   built from `PM_PUBLIC_BASE_URL` (`make deploy-*` defaults it to
   `http://$HOST_IP:$APP_HOST_PORT`; set it for a DNS name or TLS proxy). If
   that is unset, it is built from the request's `Host`/`X-Forwarded-*`
   headers. `imagePath` is the same URL without the host.
2. Search with `imageUrl` in place of `image` or `query` on `POST /search/query`
   or `POST /search`. It accepts the returned `imageUrl`, `imagePath`, or the
   bare `imageId`. Any host is accepted, so a caller can use whatever address
   reaches the gateway. Only the path is used, and it must name an image stored
   by step 1: Pipeline Manager reads the object from its own bucket and never
   fetches any other URL.
3. Delete the image with `DELETE /search/images/{imageId}` when it is no longer
   needed. After that, searching by its URL returns `404`.

```bash
BASE=http://<HOST_IP>:12345/manager
IMAGE_URL=$(curl -s -F "image=@frame.jpg;type=image/jpeg" "$BASE/search/images" | jq -r .imageUrl)
curl -s -X POST "$BASE/search/query" -H 'Content-Type: application/json' \
  -d "{\"imageUrl\": \"$IMAGE_URL\"}"
curl -s -X DELETE "$BASE/search/images/$(basename "$IMAGE_URL")"
```

## Summarizing a Video in One Call

`POST /summary/video` summarizes a video **in one pass with a single API call**.
It exists so that a client can go from an MP4 file to a summary without the
usual multi-step flow (`POST /videos`, then `POST /summary` with a full
pipeline body, then polling `GET /summary/{stateId}`): send the file, and with
`wait=true` the summary comes back in the same response.

It uses the **video modality of the VLM**, which also makes it faster than the
regular pipeline. Pipeline Manager samples frames from each chunk of the video
and sends each chunk to the VLM in **one request as a short video** (an OpenAI
`video_url` frame array), instead of one image per frame, so the model
processes a chunk in one pass. The audio transcript is
added to each chunk, and the chunk descriptions are merged into a final
summary. The run is stored as a regular summary state, so it also appears in
`GET /summary/ui` and in the UI.

> [!NOTE]
> Video input needs a VLM that supports the video modality, served by a VLM
> server that accepts `video_url` frame arrays, such as OpenVINO Model Server
> 2026.5 or later. If the server rejects the request,
> its error is returned to the caller (see [Errors](#errors)).

### Request

Send either `multipart/form-data` with the MP4 in the `video` field, or JSON
with the `videoId` of a video uploaded earlier with `POST /videos`. All other
fields are optional.

| Parameter | Default | Range | Effect on the summary |
| --------- | ------- | ----- | --------------------- |
| `video` | — | streamable MP4 | The video to upload and summarize. Only `.mp4` files are accepted, otherwise 415. It must be streamable (moov atom before mdat), otherwise 422. Send either this or `videoId`. |
| `videoId` | — | — | An already uploaded video to summarize instead of uploading one. |
| `chunkDuration` | `30` | 2-60 s | Seconds of video per chunk. Each chunk is one VLM request and one entry in `segments`, so this sets the **time resolution** of the result. Shorter chunks give finer-grained segments and catch brief events, but mean more VLM requests and a longer run. Longer chunks are faster but merge more activity into each description. |
| `samplingFrame` | `16` | 1 to `VLM_VIDEO_MAX_FRAMES` (at most 64) | Frames sampled evenly from each chunk and sent as one video. More frames capture more **motion and short actions** within a chunk; fewer frames are faster but can miss what happens between them. Each frame adds tokens and latency to the request. Some VLMs need at least 2 frames per video and reject 1. |
| `frameWidth` | `480` | 160-800 px | Width each frame is scaled to before inference (aspect ratio kept). Resolution is the **main cost driver**: larger frames keep fine detail such as text, signs and small objects but are much slower; smaller frames are faster but lose detail. |
| `evamPipeline` | `video_ingestion` | `video_ingestion`, `object_detection` | `video_ingestion` only samples frames. `object_detection` also runs an object detector and adds the detected labels to each chunk prompt, which **grounds the descriptions** in detected objects at some extra ingestion time. |
| `framePrompt` | saved setting | text, at most 20000 characters | The question the VLM answers for each chunk. Steers **what the segment descriptions focus on** (for example, people and vehicles, or safety events). |
| `summarySinglePrompt` | saved setting | text containing `%data%`, at most 20000 characters | Turns all chunk descriptions into the final summary when they fit in one request. Sets the **style and focus of the final summary**. `%data%` marks where the descriptions are inserted; a prompt without it returns 400. |
| `summaryMapPrompt`, `summaryReducePrompt` | saved setting | text containing `%data%`, at most 20000 characters | Used instead of `summarySinglePrompt` for long videos: the map prompt condenses groups of chunk descriptions, and the reduce prompt merges them into the final summary. |
| `includeAudio` | `true` | boolean | Transcribes the audio track and adds the matching transcript to each chunk prompt, so **speech and narration** shape the summary. Adds transcription time. Returns 503 when no audio model is available; send `false` for silent videos or to skip it. |
| `audioModel` | audio service default | a model from `GET /audio/models` | Transcription model. Larger models transcribe more accurately but are slower. |
| `useFullTranscriptSummary` | saved setting | boolean | Also summarizes the whole transcript and merges it into the final summary. Useful for speech-heavy videos such as talks; adds one more LLM request. |
| `name`, `tags` | file name, none | text, at most 255 characters each | Name and tags for the uploaded video in the library. Send tags comma-separated, as a repeated `tags` field, or as a JSON array. Metadata only. |
| `title` | video name | text, at most 255 characters | Title of the summary in the summary list. Metadata only. |

Query parameters:

| Parameter | Default | Effect |
| --------- | ------- | ------ |
| `wait` | `false` | `true` waits for the run and returns the summary and segments in the response (201). `false` returns `status: queued` at once; follow the run with `GET /summary/{summaryPipelineId}` or in the UI. |
| `timeoutSeconds` | `600` | With `wait=true`, how long to wait (1-3600 s). On timeout the response is 202 with `status: inProgress`, and the run continues. |

Omitted prompts fall back to the saved settings (`/app/settings`), then to the
deployment defaults. `chunkDuration`, `samplingFrame` and `frameWidth` do not
use the saved settings; the endpoint has its own defaults, tuned for video
input. `samplingFrame` above `VLM_VIDEO_MAX_FRAMES` (default `32`, set with
`PM_VLM_VIDEO_MAX_FRAMES` in `.env`) returns 400; keep that limit at or below
the VLM server's own video frame limit.

### Examples

These examples use the `Coco Walking in Berkeley.mp4` sample video from the
OpenVINO Notebooks sample data. It is a short (about 10 s) streamable MP4 with
an audio track.

```bash
BASE=http://<HOST_IP>:12345/manager

curl -L -o coco.mp4 \
  "https://storage.openvinotoolkit.org/repositories/openvino_notebooks/data/data/video/Coco%20Walking%20in%20Berkeley.mp4"
```

Upload and summarize in one call, and wait for the summary:

```bash
curl -X POST "$BASE/summary/video?wait=true&timeoutSeconds=300" \
  -F "video=@coco.mp4;type=video/mp4" \
  -F chunkDuration=5 \
  -F samplingFrame=8 \
  -F frameWidth=480
```

With `chunkDuration=5` the 10-second video gives two segments of 8 frames
each. The response (descriptions shortened):

```json
{
  "summaryPipelineId": "7c1d2e3f-4a5b-6c7d-8e9f-0a1b2c3d4e5f",
  "videoId": "3f2b6c1e-8a4d-4f0e-9c2a-5b7d1e9f0a12",
  "status": "complete",
  "summary": "...",
  "segments": [
    { "startSeconds": 0, "endSeconds": 5, "summary": "..." },
    { "startSeconds": 5, "endSeconds": 10, "summary": "..." }
  ]
}
```

Start the run without waiting, then follow it:

```bash
curl -X POST "$BASE/summary/video" -F "video=@coco.mp4;type=video/mp4"
# {"summaryPipelineId":"7c1d...","videoId":"3f2b...","status":"queued"}

curl "$BASE/summary/7c1d2e3f-4a5b-6c7d-8e9f-0a1b2c3d4e5f"
```

Summarize a video that is already uploaded, without audio, with a custom
prompt:

```bash
curl -X POST "$BASE/summary/video?wait=true" \
  -H "Content-Type: application/json" \
  -d '{
        "videoId": "3f2b6c1e-8a4d-4f0e-9c2a-5b7d1e9f0a12",
        "includeAudio": false,
        "framePrompt": "Describe the people and animals in this clip and what they do."
      }'
```

### Errors

| Status | When |
| ------ | ---- |
| 400 | The request is invalid: both or neither of `video` and `videoId`, a value out of range or of the wrong type, text over its length limit, a summary prompt without `%data%`, or an unknown `audioModel` or `evamPipeline`. |
| 400-499 from the VLM server | With `wait=true`, the VLM server rejected the video input, for example too many frames, or a single frame for a model that needs at least two. Its status and message are returned. |
| 404 | No video with this `videoId`, or, with `wait=true`, the summary was deleted before it finished. |
| 415 | The uploaded file is not an MP4 (`.mp4`). |
| 422 | The uploaded MP4 is not streamable. |
| 502 | With `wait=true`, the VLM or summary step failed without a 4xx status from the VLM server. |
| 503 | `includeAudio` is true but no audio transcription model is available. |

A VLM failure returns the summary IDs and the VLM server's status, so the run
can be inspected or deleted:

```json
{
  "statusCode": 400,
  "message": "VLM video inference failed (HTTP 400): Requested video FPS exceeds maximum decoded frame count",
  "summaryPipelineId": "7c1d2e3f-4a5b-6c7d-8e9f-0a1b2c3d4e5f",
  "videoId": "3f2b6c1e-8a4d-4f0e-9c2a-5b7d1e9f0a12",
  "upstreamStatus": 400
}
```

Rejections such as this one are not retried. Without `wait`, the failure is
recorded on the summary state: `GET /summary/{summaryPipelineId}` returns it
in `lastError`, and the UI shows it.

## Cross-checking Summary Segments

`POST /summary/{stateId}/verify` asks the VLM again about segments of a
summary that has already run, and returns the new description next to the
original one. Use it to **cross-check a segment description** (for example,
from an agent that doubts a caption, or to compare video and image input)
without running the whole summary again.

It re-uses the frames that the summary stored when it ran, so the video is not
read or decoded again. Each segment is one chunk of the original run, and its
frames are sent to the VLM in one request, either as a short video or as
separate images. The run is not changed: the result is returned only in the
response. It works for summaries from both `POST /summary` and
`POST /summary/video`, for any segment that was described successfully.

### Verification Request

Send JSON. All fields are optional; an empty body (or `{}`) verifies every
segment.

| Parameter | Default | Range | Effect |
| --------- | ------- | ----- | ------ |
| `startSeconds` | `0` | number, 0 or more | Start of the time range to verify. |
| `endSeconds` | end of the video | number, at least `startSeconds` | End of the time range. Segments that overlap the range are verified; a segment that only touches its start or end is not. When `startSeconds` equals `endSeconds`, the segment that contains that instant is verified. Pass a segment's `start_s`/`end_s` from the MCP timeline, or `startSeconds`/`endSeconds` from `POST /summary/video`, to verify exactly that segment. |
| `mode` | `video` | `video`, `image` | `video` sends the segment's frames as one short video (the VLM's video modality), so the model sees **motion and order**. `image` sends them as separate images, as the regular pipeline does. Comparing both shows whether a description depends on the input mode. In `video` mode, a segment with more frames than `VLM_VIDEO_MAX_FRAMES` returns 400; use `image` for it. |
| `framePrompt` | the run's own frame prompt | text, at most 20000 characters | The question for the VLM. Leave it out to repeat the original question and compare like with like; set it to **ask a specific question** about the segment (for example, "Is anyone wearing a helmet? Answer yes or no."). An empty value uses the run's prompt. |
| `includeTranscript` | `true` | boolean | Adds the audio transcript of the segment to the prompt, as the original run did. Send `false` to check what the VLM sees in the frames alone. |
| `includeDetectedObjects` | `true` | boolean | Adds the objects detected in the segment's frames (runs that used `object_detection`) to the prompt. Send `false` to check the description without them. |

At most 10 segments are verified per request, one at a time, so a
verification does not crowd out running summaries. Narrow a longer range with
`startSeconds` and `endSeconds`.

### Example

Verify the second segment of the summary from the example above, as a video
and then as images with a specific question:

```bash
curl -X POST "$BASE/summary/7c1d2e3f-4a5b-6c7d-8e9f-0a1b2c3d4e5f/verify" \
  -H "Content-Type: application/json" \
  -d '{ "startSeconds": 5, "endSeconds": 10 }'

curl -X POST "$BASE/summary/7c1d2e3f-4a5b-6c7d-8e9f-0a1b2c3d4e5f/verify" \
  -H "Content-Type: application/json" \
  -d '{
        "startSeconds": 5,
        "endSeconds": 10,
        "mode": "image",
        "framePrompt": "Is there a dog on a leash? Answer yes or no, then explain briefly.",
        "includeTranscript": false
      }'
```

The response (descriptions shortened):

```json
{
  "summaryPipelineId": "7c1d2e3f-4a5b-6c7d-8e9f-0a1b2c3d4e5f",
  "videoId": "3f2b6c1e-8a4d-4f0e-9c2a-5b7d1e9f0a12",
  "mode": "video",
  "originalMode": "video",
  "model": "...",
  "segments": [
    {
      "startSeconds": 5,
      "endSeconds": 10,
      "frameCount": 8,
      "originalSummary": "...",
      "verificationSummary": "...",
      "inferenceSeconds": 3.1
    }
  ]
}
```

`originalMode` is how the run itself sent frames to the VLM, and `model` is
the VLM that produced `verificationSummary`.

### Verification Errors

| Status | When |
| ------ | ---- |
| 400 | The body is not a JSON object, a value is out of range or of the wrong type, `endSeconds` is before `startSeconds`, `mode` is unknown, the range selects more than 10 segments, or a segment has too many frames for `video` mode. |
| 400-499 from the VLM server | The VLM server rejected a segment, for example a single-frame segment in `video` mode for a model that needs at least two frames. Its status is returned, with `upstreamStatus`. |
| 404 | No summary with this ID, the summary has no described segments yet, or no described segment overlaps the range. |
| 502 | The VLM server could not be reached, failed without a 4xx status, or returned an empty description. |

## Using the OpenAPI Specification Offline

The Pipeline Manager OpenAPI spec is available in two ways:

**From the repository:**

The file [`docs/user-guide/_assets/vss-api.yaml`](_assets/vss-api.yaml) can be loaded into any OpenAPI-compatible tool:

- [Swagger Editor](https://editor.swagger.io/) — paste or import the YAML to browse and try endpoints
- [Bruno](https://www.usebruno.com/) — import the YAML file to generate a ready-to-use request collection

**From a running instance:**

The Pipeline Manager also serves its spec at runtime:

```bash
# JSON format
curl http://<HOST_IP>:<APP_HOST_PORT>/manager/swagger/json

# YAML format
curl http://<HOST_IP>:<APP_HOST_PORT>/manager/swagger/yaml
```
