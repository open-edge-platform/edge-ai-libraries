# VSS API lifecycle reference

Sources verified against `docs/user-guide/_assets/vss-api.yaml`, Pipeline Manager NestJS controllers, `pipeline-manager/src/sockets/events.gateway.ts`, event enums, nginx compose/config, and `search-ms/server.py`.

## Base URLs

| Service | Default URL | Notes |
| --- | --- | --- |
| Pipeline Manager via nginx | `http://<HOST_IP>:12345/manager` | External default. Prefix `/manager` is stripped by nginx before forwarding to Pipeline Manager. |
| Pipeline Manager direct | `http://<HOST_IP>:3001` | Host port from `PM_HOST_PORT`; internal service listens on `3000`. |
| Socket.IO via nginx | `http://<HOST_IP>:12345`, path `/ws/` | Gateway is configured with `path: '/ws/'`; clients emit `join` with a state/room ID. |
| Search microservice direct | `http://<HOST_IP>:7890` | FastAPI service, internal port `8000`. |

## Upload video

### `POST /videos`

Through nginx: `POST /manager/videos`.

Content type: `multipart/form-data`.

Fields:

| Field | Type | Required | Notes |
| --- | --- | --- | --- |
| `video` | file | yes | Controller expects field name `video`; uploaded MP4 must be streamable or returns 422. |
| `name` | string | no | Display name; trimmed, falls back to the uploaded file's original name when empty, capped at 255 characters. |
| `tags` | string | no | Comma-separated string, split/trimmed into an array. |

Example:

```bash
curl -X POST http://localhost:12345/manager/videos \
  -F 'video=@./sample.mp4' \
  -F 'tags=demo,api'
```

Typical response:

```json
{"videoId":"0f7e..."}
```

Related reads:

- `GET /videos` (`/manager/videos`) returns `{ "videos": [ ... ] }`.
- `GET /videos/{videoId}` returns `{ "video": { "videoId", "name", "url", "tags", "createdAt", "updatedAt", "searchEmbeddings", "textEmbeddings", ... } }` or 404.
  - `searchEmbeddings`: `true` once frame embeddings exist (never downgraded by a later failed run), `false` if DataPrep rejected the request or the batch item failed, `null` if never requested. A client-side timeout leaves it unchanged.
  - `textEmbeddings`: `true` once a summary chunk caption was embedded (`make deploy-unified`, `make deploy-dual`), otherwise `null`.
  - Uploaded videos only; live cameras report progress through `GET /streams`.
- `POST /videos/{videoId}/copy` adds an uploaded video again as a new video (new `videoId`, same name, file copied inside the object store) and returns `{ "videoId": "<new id>" }`. The copy needs its own embeddings. With `MM_DATAPREP_ALLOW_DUPLICATE_UPLOADS=false`, embedding the copy returns `409` and the copy is removed.

## Start summarization

### `POST /summary`

Through nginx: `POST /manager/summary`.

JSON body (`frameOverlap` and `multiFrame` may be omitted; see below):

```json
{
  "videoId": "<videoId>",
  "title": "Programmatic summary",
  "sampling": {
    "chunkDuration": 30,
    "samplingFrame": 4,
    "frameOverlap": 1,
    "multiFrame": 5
  },
  "evam": {
    "evamPipeline": "video_ingestion"
  }
}
```

Key fields:

| Field | Required | Notes |
| --- | --- | --- |
| `videoId` | yes | Must refer to an uploaded video. |
| `title` | yes | Missing title returns 400. |
| `sampling.chunkDuration` | yes | Chunk duration in seconds. |
| `sampling.samplingFrame` | yes | Number of sampled frames per chunk. |
| `sampling.frameOverlap` | no | Frame overlap count. An explicit value (including `0`) wins; omitted falls back to the saved `/app/settings` value, then the env default. |
| `sampling.multiFrame` | no | If sent, must equal `frameOverlap + samplingFrame` (400 `Multi frame mismatch`) and must not exceed the configured maximum. If omitted, it is derived as `frameOverlap + samplingFrame`. |
| `evam.evamPipeline` | no | Enum: `video_ingestion` or `object_detection` (other values return 400). Omitted falls back to the saved `/app/settings` value, then `object_detection`. |
| `prompts.*` | no | Optional frame/summary/audio prompt overrides. |
| `audio.audioModel` | no | Optional transcription model ID. `useFullTranscriptSummary` optional. |
| `produceFinalSummary` | no | Optional boolean; controls final map-reduce summary. |

Response (`201`):

```json
{"summaryPipelineId":"<stateId>"}
```

The returned `summaryPipelineId` is the summary state ID, the Socket.IO room name, and the path parameter for summary retrieval.

## Fetch summaries

### `GET /summary/{stateId}`

Through nginx: `GET /manager/summary/{stateId}`. Returns a UI-friendly state or `null` if absent.

Representative response shape:

```json
{
  "stateId": "<stateId>",
  "title": "Programmatic summary",
  "videoId": "<videoId>",
  "summary": "Summary text (streams in; partial until videoSummaryStatus is complete)",
  "chunks": [],
  "frames": [],
  "frameSummaries": [],
  "chunkingStatus": "complete",
  "videoChunkingStatus": "complete",
  "videoSummaryStatus": "complete",
  "frameSummaryStatus": {"na": 0, "queued": 0, "ready": 0, "inProgress": 0, "complete": 3, "error": 0},
  "queuePosition": null,
  "lastError": null,
  "createdAt": "2026-06-23T17:22:05.000Z",
  "systemConfig": {},
  "inferenceConfig": {}
}
```

Status values are `na`, `queued` (waiting for an ingestion slot), `ready`, `inProgress`, `complete`, and `error` (failed after retries; terminal for that step). `frameSummaryStatus` counts frame summaries per status and always carries every key.

- `queuePosition`: 1-based place in the ingestion queue while `chunkingStatus` is `queued`, else `null`.
- `lastError`: reason the pipeline stopped when a step is in `error`, else `null`.
- `createdAt`: when the summary state was created.

Completion: `videoSummaryStatus: "complete"`. The `summary` text streams into the state while the final summary is generated, so a non-empty `summary` alone may be partial. Treat `videoSummaryStatus` or `chunkingStatus` equal to `error` as terminal failure and report `lastError`.

### `GET /summary/{stateId}/raw`

Through nginx: `GET /manager/summary/{stateId}/raw`. Returns raw persisted state, including `lastError`, `status.dataStoreUpload`, `status.summarizing`, `status.chunking`, `status.videoChunking`, `video`, `chunks`, `frames`, `frameSummaries`, and optional `audio`.

### Other summary endpoints

- `GET /summary` returns all raw summary states.
- `GET /summary/ui` returns all states in UI-friendly format.
- `DELETE /summary/{stateId}` deletes a state and returns `{ "message": "State deleted successfully" }`.

## Socket.IO progress events

Gateway configuration: `path: '/ws/'`, CORS `*`. Through nginx, connect to the app origin (`http://localhost:12345`) with Socket.IO path `/ws/`.

Client-to-server event:

| Event | Payload | Purpose |
| --- | --- | --- |
| `join` | `stateId` string | Joins the room named by the summary state ID. Required before state-specific summary events are received. |

Server-to-client events:

| Event | Payload source/shape | Purpose |
| --- | --- | --- |
| `summary:sync/{stateId}` | UI state | Full UI state sync. |
| `summary:sync/{stateId}/status` | UI status object | Chunking, video chunking, frame summary, video summary, and optional audio statuses, plus `queuePosition` and `lastError`. |
| `summary:sync/{stateId}/chunks` | `{ "chunks": [...], "frames": [...] }` | Sent as each chunk arrives. `chunks` is always the full chunk list (a chunk's end time depends on whether a later chunk exists); `frames` holds only the new chunk's frames (empty when only chunk metadata is resent). Accumulate frames client-side. |
| `summary:sync/{stateId}/frameSummary` | `{ "stateId", "summary", "frames", "frameKey", "startFrame", "endFrame", "status", ... }` | Per-frame/chunk caption/summary update. |
| `summary:sync/{stateId}/inferenceConfig` | inference config object | Model/device/pipeline info. |
| `summary:sync/{stateId}/summary` | `{ "stateId", "summary" }` | Final summary text; an empty `summary` means partial text was cleared before a retry. |
| `summary:sync/{stateId}/summaryStream` | string chunk | Streaming summary chunk from `pipeline.summary.stream`. |
| `search:sync` | none | Search notification. |
| `search:update` | SearchQuery object | Managed search query state/results update. |
| `search:refreshed` | `{ "queryId", "lastRefreshedAt" }` | A watched query re-ran with unchanged results; only its timestamp moved. |
| `videos:sync` | `{ "videoId", "action": "updated" \| "deleted" }` | Video library changed (edit/delete). |
| `tags:sync` | none | The `GET /tags` list changed. |
| `streams:sync` | live stream list | Live-stream snapshots, sent only to sockets that emitted `streams:subscribe` (room `streams`). |

Other client-to-server events: `streams:subscribe` / `streams:unsubscribe` (no payload) join/leave the live-streams room.

Internal event enum names include `socket.stateSync`, `socket.state.status`, `socket.state.chunking`, `socket.frame.summary`, `socket.state.config`, `socket.summary`, `socket.search.notification`, `socket.search.update`, `socket.search.refreshed`, `socket.streams.sync`, `socket.videos.sync`, and `socket.tags.sync`; clients listen to the public Socket.IO names above, not the internal enum strings.

## Search through Pipeline Manager

Search must be enabled (`make deploy-search`, `make deploy-dual`, or `make deploy-unified`). Two modes are available through Pipeline Manager; a third path bypasses it entirely.

| | One-off `POST /search/query` | Managed `POST /search` |
| --- | --- | --- |
| Persistence | Not saved; result returned and discarded | Saved to Postgres; retrievable by `queryId` |
| `tags` | Accepted in DTO, **not forwarded** to search-ms | Stored as `string[]`, **forwarded** on every run/refetch |
| `timeFilter` | `value`+`unit` normalized → forwarded; `start`/`end`/`source` accepted but **not forwarded** | `value`+`unit` normalized; computed `start`/`end` stored and forwarded on every run/refetch |
| Watch/Refetch | Not supported | `PATCH /{queryId}/watch`, `POST /{queryId}/refetch` |
| Socket event | None | `search:update` emitted after each run |

### `TimeFilterSelection`: flat object (both Pipeline Manager endpoints)

The OpenAPI spec shows a nested shape - ignore it. The actual NestJS model is flat:

| Field | Type | Notes |
| --- | --- | --- |
| `value` | number | Relative lookback amount (e.g. `24`). Must be paired with `unit`. |
| `unit` | string | `"minutes"` \| `"hours"` \| `"days"` \| `"weeks"`. Must be paired with `value`. |
| `start` | ISO 8601 string | Absolute start. Stored by managed search; **not forwarded** by one-off endpoint. |
| `end` | ISO 8601 string | Absolute end. Same behaviour as `start`. |
| `source` | string | Label only (`"quick"`, `"relative"`). Stored; never sent to search-ms. |

`normalizeTimeFilter()` converts `value`+`unit` into computed `start`/`end` ISO timestamps sent to search-ms. If either is missing or invalid, **no time filter is forwarded**.

---

## Search images: `POST /search/images`, `DELETE /search/images/{imageId}`

Upload a query image for image search (`make deploy-search`/`make deploy-dual` only; 400 otherwise).
Multipart field `image`; `.jpg`/`.jpeg`/`.png`/`.webp` whose bytes match the
extension; at most 2 MB (413), wrong type 415. Stored in the Pipeline Manager
MinIO bucket under `search-images/`.

```json
{
  "imageId": "3f1c...e9.jpg",
  "imageUrl": "http://<HOST_IP>:12345/datastore/<bucket>/search-images/3f1c...e9.jpg",
  "imagePath": "/datastore/<bucket>/search-images/3f1c...e9.jpg",
  "contentType": "image/jpeg",
  "size": 48213
}
```

The host in `imageUrl` comes from `PM_PUBLIC_BASE_URL` (set by `scripts/deploy.sh`),
else the request's forwarded host. `DELETE` returns 400 for a malformed id and
404 when the image does not exist.

## One-off search: `POST /search/query`

Through nginx: `POST /manager/search/query`. Result returned immediately; nothing persisted.

### Request body (`SearchQueryDTO`)

| Field | Type | Required | Notes |
| --- | --- | --- | --- |
| `query` | string | one of three | Natural-language search text. |
| `image` | string | one of three | Base64 or data URL image (`make deploy-search`/`make deploy-dual` only). |
| `imageUrl` | string | one of three | `imageUrl`, `imagePath` or `imageId` from `POST /search/images`; loaded from MinIO by Pipeline Manager. Other URLs return 400, deleted images 404. |
| `tags` | string | no | Comma-separated (e.g. `"outdoor,night"`). Accepted, **not forwarded** - no tag filtering on this path. Use managed `POST /search` or direct search-ms for tag filtering. |
| `timeFilter` | object | no | Only `value`+`unit` produce a forwarded range. `start`, `end`, `source` are accepted but ignored here. |

### Examples

```bash
# Minimal
curl -sS -X POST http://localhost:12345/manager/search/query \
  -H 'Content-Type: application/json' \
  -d '{"query": "person walking"}' | python3 -m json.tool

# All fields (tags and source are accepted but silently ignored)
curl -sS -X POST http://localhost:12345/manager/search/query \
  -H 'Content-Type: application/json' \
  -d '{"query":"car parked at intersection","tags":"outdoor,night","timeFilter":{"value":24,"unit":"hours","source":"quick"}}' \
  | python3 -m json.tool
```

### Response (`200 OK`)

```json
{
  "results": [{
    "query_id": "<server-generated-uuid>",
    "results": [{
      "id": null,
      "metadata": {
        "video_id": "<videoId>", "video_url": "http://...", "video_path": "...",
        "segment_start": 0, "segment_end": 30,
        "timestamp": 12.3, "seek_timestamp": 12.3, "relevance_score": 0.82,
        "tags": "outdoor,night", "created_at": "2026-06-01T00:00:00Z",
        "fps": 30.0, "clip_duration": 30, "frames_in_clip": 900,
        "total_frames": 3600, "rank": 1, "aggregated": true
      },
      "page_content": "Video segment from 0s to 30s, seeking to 12.3s",
      "type": "Document", "frame_scores": []
    }],
    "aggregation_stats": {
      "total_frame_matches": 8, "segments_created": 3,
      "segments_after_filtering": 2, "final_results": 1,
      "processing_time_ms": 14.2, "segmentation_time_ms": 1.1,
      "scoring_time_ms": 0.6, "filtering_time_ms": 0.3, "formatting_time_ms": 0.2
    }
  }]
}
```

Key fields: `metadata.video_id` matches `POST /videos` response; `segment_start`/`segment_end` are boundaries in seconds; `seek_timestamp` is the best seek point; `relevance_score` is cosine similarity (higher = more relevant). `aggregation_stats` counts raw frame hits → segments → filtered segments → final results, with per-step timing in ms. Alternative shapes: `{"aggregation_enabled":false,"frame_count":N}` or `{"aggregation_failed":true,"error":"...","fallback_frame_count":N}`.

---

## Managed/persistent search: `POST /search`

Through nginx: `POST /manager/search`. Saves a `SearchQuery` to Postgres, runs immediately, returns the initial state. Supports polling, watch mode, and refetch.

### Request body (`SearchQueryDTO`)

| Field | Type | Required | Notes |
| --- | --- | --- | --- |
| `query` | string | **yes** | Stored and forwarded to search-ms on every run. |
| `tags` | string | no | Comma-separated. Split → `string[]`, stored, **forwarded** on every run/refetch; OR-matched server-side. |
| `timeFilter` | object | no | `value`+`unit` normalized to `start`/`end`, stored in DB, forwarded on every run/refetch. `source` stored as label only. |

### Example

```bash
curl -sS -X POST http://localhost:12345/manager/search \
  -H 'Content-Type: application/json' \
  -d '{"query":"person walking near a vehicle","tags":"outdoor,daytime","timeFilter":{"value":7,"unit":"days","source":"quick"}}' \
  | python3 -m json.tool
```

### Response (`201 Created`)

```json
{
  "queryId": "3f4a...", "query": "person walking near a vehicle",
  "watch": false, "results": [], "queryStatus": "running",
  "tags": ["outdoor", "daytime"],
  "timeFilter": {"value":7,"unit":"days","start":"2026-06-16T...","end":"2026-06-23T...","source":"quick"},
  "createdAt": "2026-06-23T17:22:05Z", "updatedAt": "2026-06-23T17:22:05Z"
}
```

`queryStatus`: `"running"` → in progress | `"idle"` → results ready | `"error"` → failed (`errorMessage` field set). `tags` is always `string[]` in the response; `timeFilter` has computed `start`/`end` added.

### Poll, watch, refetch

```bash
QUERY_ID="3f4a..."

# Poll until idle/error
while true; do
  S=$(curl -sS "http://localhost:12345/manager/search/$QUERY_ID" \
    | python3 -c 'import json,sys; print(json.load(sys.stdin)["queryStatus"])')
  [ "$S" = "idle" ] || [ "$S" = "error" ] && break; sleep 2
done
curl -sS "http://localhost:12345/manager/search/$QUERY_ID" | python3 -m json.tool

# Watch mode (reruns automatically when new embeddings arrive; emits search:update over Socket.IO)
curl -sS -X PATCH "http://localhost:12345/manager/search/$QUERY_ID/watch" \
  -H 'Content-Type: application/json' -d '{"watch": true}'

# Watch, gated by score: only frames scoring >= 0.3 are ranked on each refresh
# (saved on the query; a changed value re-runs it right away)
curl -sS -X PATCH "http://localhost:12345/manager/search/$QUERY_ID/watch" \
  -H 'Content-Type: application/json' -d '{"watch": true, "minPeakScore": 0.3}'

# Refetch with stored filter
curl -sS -X POST "http://localhost:12345/manager/search/$QUERY_ID/refetch"

# Refetch with new time filter (updates stored filter)
curl -sS -X POST "http://localhost:12345/manager/search/$QUERY_ID/refetch" \
  -H 'Content-Type: application/json' -d '{"timeFilter":{"value":48,"unit":"hours"}}'
```

Other endpoints: `GET /manager/search` (all queries), `GET /manager/search/watched`, `GET /manager/search/{queryId}`, `DELETE /manager/search/{queryId}`.

---

## Direct search microservice

Bypasses Pipeline Manager. Use when you need tag filtering on a one-off query or explicit absolute date ranges.

Base URL: `http://<HOST_IP>:7890`. Body is a **list** of `QueryRequest` objects.

| Field | Type | Required | Notes |
| --- | --- | --- | --- |
| `query_id` | string | **yes** | Client-supplied; echoed in response. |
| `query` | string | **yes** | Search text. If `time_filter` is omitted, NLP parsing may derive a range from query text. |
| `tags` | string[] | no | OR-matched server-side against result metadata. |
| `time_filter.start` | ISO 8601 | required if `time_filter` present | Absolute range start; suppresses NLP time parsing. |
| `time_filter.end` | ISO 8601 | required if `time_filter` present | Absolute range end. |

```bash
# Minimal
curl -sS -X POST http://localhost:7890/query \
  -H 'Content-Type: application/json' \
  -d '[{"query_id":"q1","query":"person walking"}]'

# With tags and absolute time range
curl -sS -X POST http://localhost:7890/query \
  -H 'Content-Type: application/json' \
  -d '[{"query_id":"q1","query":"car parked at intersection","tags":["outdoor","night"],"time_filter":{"start":"2026-06-01T00:00:00Z","end":"2026-06-23T23:59:59Z"}}]' \
  | python3 -m json.tool
```

Response: same `{ "results": [ { "query_id", "results", "aggregation_stats" } ] }` structure; `query_id` echoes the client-supplied value.

Other endpoints: `GET /health` → `{"status":"ok","timestamp":"..."}`, `GET /watcher-last-updated`, `GET /initial-upload-status`.

---

## Search embeddings for uploaded video

### `POST /videos/search-embeddings/{videoId}`

Through nginx: `POST /manager/videos/search-embeddings/{videoId}`. Requires search feature to be on. Starts embedding creation for an already uploaded video and returns the downstream response when `status` is `success`; otherwise the controller raises 422.

Example:

```bash
curl -X POST http://localhost:12345/manager/videos/search-embeddings/$VIDEO_ID
```

The outcome is recorded on the video: `GET /manager/videos/$VIDEO_ID` returns `.video.searchEmbeddings` as `true` on success and `false` on failure.

---

## Edit or delete a video

### `PATCH /videos/{videoId}`

Renames a video and/or replaces its tags. The body takes only `name` and `tags`, and needs at least one of them. In search deployments, changed tags are written to the video's existing embeddings, new tags are added to `GET /tags`, and tags no video or live stream uses any more are removed from it. A tag change returns 409 while the video is being indexed or summarized.

```bash
curl -X PATCH http://localhost:12345/manager/videos/$VIDEO_ID \
  -H 'Content-Type: application/json' \
  -d '{"name":"Loading dock","tags":["outdoor","daytime"]}'
```

Response: `{ "video": { ... }, "updatedEmbeddings": 42 }`.

### `DELETE /videos/{videoId}`

Deletes the stored file, its embeddings, its summaries and its record; its tags leave `GET /tags` unless another video or a live stream uses them. Returns 409 while the video is being indexed or summarized; the body lists any running summaries in `activeSummaryIds`. Response: `{ "videoId": "...", "deletedSummaryIds": [ ... ] }`.

Socket.IO: `videos:sync` (`{ videoId, action: "updated" | "deleted" }`) after an edit or delete; `tags:sync` (no payload) whenever the `GET /tags` list changes.

---

## Live RTSP streams

Available only when Pipeline Manager has a DataPrep endpoint configured
(`STREAMS_DATAPREP_ENDPOINT`, falling back to `SEARCH_DATAPREP_ENDPOINT`). In
summary-only mode that value is empty and every route below returns `503`.
Pipeline Manager proxies these to the Multimodal DataPrep `/media/streams`
API; it holds no stream state of its own.

Through nginx, prefix each path with `/manager`.

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/streams` | Register and start one RTSP camera; returns `stream_id` |
| `POST` | `/streams/batch` | Register several cameras, per-item accept/reject |
| `GET` | `/streams` | List streams; filter with `state=` and repeated `tags=` |
| `GET` | `/streams/{streamId}` | One stream: config, state, stats, last error |
| `PATCH` | `/streams/{streamId}` | Update tags, frame interval, detection settings, description, or `state` (`paused`/`running`) |
| `DELETE` | `/streams/{streamId}` | Stop and deregister; `purge_embeddings` / `purge_media` flags |
| `DELETE` | `/streams` | Bulk delete by `stream_ids` |

The `stream_url` is **not** updatable — delete and re-create instead.
Responses always carry the **redacted** URL (no `user:pass@`), so a credentialed
URL is never echoed back, logged, or persisted by Pipeline Manager.

Example:

```bash
HOST=http://localhost:12345

STREAM_ID=$(curl -s -X POST "$HOST/manager/streams" \
  -H 'Content-Type: application/json' \
  -d '{"stream_url":"rtsp://camera-host:554/stream","stream_name":"lobby-cam","tags":["lobby"]}' \
  | jq -r .stream.stream_id)

curl -s "$HOST/manager/streams/$STREAM_ID" | jq .
curl -s -X PATCH "$HOST/manager/streams/$STREAM_ID" \
  -H 'Content-Type: application/json' -d '{"state":"paused"}' | jq .
curl -s -X DELETE "$HOST/manager/streams/$STREAM_ID?purge_embeddings=true&purge_media=true" | jq .
```

UI clients additionally emit `streams:subscribe` on the websocket while a
stream view is open and receive `streams:sync` snapshots; the server only polls
DataPrep while at least one subscriber is present.

## Map locations: `GET /geo/intersections`

Locations for the search UI's Geo Spatial Map View. Through nginx, prefix the
path with `/manager`. With nothing configured it returns `source: "none"` and
no intersections.

```bash
curl -s http://localhost:12345/manager/geo/intersections | jq .
```

```json
{
  "source": "geo-api",
  "stale": false,
  "fetchedAt": "2026-11-05T08:30:00.000Z",
  "intersections": {
    "intersection_1": {
      "label": "Intersection 1",
      "lat": 37.5,
      "lon": -122.2,
      "cameras": {
        "intersection_1-camera1": { "label": "intersection_1-south", "direction": "south" }
      }
    }
  }
}
```

- `source`: `geo-api` (from `GEO_API_URL`), `fallback` (the locations file) or `none`.
- `stale`: `true` when `GEO_API_URL` is set but its last request failed, so the
  last copy or the file is served.
- `fetchedAt`: time of the last refresh; `null` when `source` is `none`.
