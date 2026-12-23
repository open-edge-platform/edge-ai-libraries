<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# VSS MCP server reference

Sources: `mcp/src/**`, `mcp/compose.yaml`, `docker/compose.mcp.yaml`,
`pipeline-manager/src/search/**`.

## Request flow

```text
agent --Streamable HTTP--> nginx gateway http://<VSS_IP>:12345/mcp --> MCP server (:8000/mcp)
      --HTTP--> nginx gateway http://<VSS_IP>:12345/manager/... --> Pipeline Manager
```

The server calls only the gateway, never `pipeline-manager:3000`, so every URL
it hands to an agent is one it has reached itself.

## Behaviours worth knowing

- **Surface follows the deployment.** `GET /app/features` is read once at
  startup. Tools, resources and prompts for a disabled feature are never
  registered. There is no way to force the surface by hand.
- **`vss_summarize_video` returns only the final summary**, in full; with
  `final_summary=false` it returns the full timeline instead.
  `vss_get_video_summary_timeline` always returns the timeline.
- **`video_input=true` summarizes in one pass.** `vss_summarize_video` then
  posts the video id to `POST /summary/video`, which uses the VLM's video
  modality to send each chunk's frames as one short video (defaults 30 s chunks / 16 frames, plus
  `frame_width`), then polls the same state. It always makes a final summary
  and takes no `frame_overlap`; a VLM server without video input fails the run
  with its own error.
- **`vss_verify_summary_segments` cross-checks captions.** It posts to
  `POST /summary/{stateId}/verify` for the newest completed run of `video_id`
  (or `state_id`), which re-captions the segments overlapping `start_s`-`end_s`
  (at most 10) from the frames that run stored in MinIO, and returns
  `original_caption` next to `verification_caption`. Pass a timeline entry's
  `start_s`/`end_s` to check exactly that segment. `mode="video"` sends the
  frames as one short video, `"image"` as separate images; `prompt` replaces the
  run's frame prompt. It runs synchronously (client timeout at least 600 s),
  stores nothing, and Pipeline Manager errors (400/404, or the VLM server's
  own 4xx) come back as tool errors with their message.
- **Summaries use the VSS defaults.** `vss_summarize_video` sends
  `produceFinalSummary: true` and polls until `videoSummaryStatus` is
  `"complete"`, like the UI. Sampling defaults to 18 s chunks and 6 frames
  (capped to the deployment's `multiFrame` minus overlap), i.e. the built-in
  Balanced preset; these stay fixed in the MCP server, whereas the UI's New
  summary dialog starts from the saved `/app/settings` defaults and presets.
  Overlap and EVAM pipeline follow `GET /app/config` (which includes saved
  settings overrides), and audio is on, with `meta.defaultAudioModel` when
  there is one. Each can be overridden; invalid values are rejected before
  `POST /summary`. With
  `final_summary=false`, `videoSummaryStatus` ends at `"na"`, so polling keys
  off chunking completion plus a drained `frameSummaryStatus`. Summary-based
  indexing (`vss_index_video`) stays chunk-only without audio. If the wait
  budget runs out, the tool returns a `state_id` for `vss_get_video_summary_timeline`.
  `"error"` in `chunkingStatus`, `videoChunkingStatus`, or
  `videoSummaryStatus` is terminal (`summary_error` in `src/projections.py`):
  the wait stops at once and the result carries `completed=false`,
  `failed=true`, and the run's redacted `lastError` as `error`.
- **Searches are persisted.** `vss_search_video` creates a query with
  `POST /search`, as the UI does, then polls `GET /search/{queryId}` until
  `queryStatus` leaves `running` (default budget 60 s, or `wait_seconds`). It
  returns `query_id` and `status`; `status: "running"` means fetch the hits
  later with `vss_get_search`, which with `refresh=true` (or `start`/`end`)
  re-runs it via `POST /search/{id}/refetch` first. `vss_list_searches` and
  `vss_watch_search`/`vss_stop_watch` wrap `GET /search` and `PATCH /search/{id}/watch`. A failed query (`queryStatus: "error"`) is
  returned as a tool error.
- **Watching is tracking.** `vss_watch_search` watches an existing search by
  `query_id`; `vss_search_video` creates it (`query`, `image`, or `from_hit`,
  which fetches the hit's crop with `GET /frames` and searches by it). A
  search without a relative window first gets a 5-minute one through
  `POST /search/{id}/refetch`, which Pipeline Manager slides forward on every
  refresh; a search that already has one keeps it. An unwatched search is
  then watched with `PATCH /search/{id}/watch`. Polling changes nothing on a
  search already set up that way. Polls read `GET /search/{id}` and return
  hits newer than `cursor` (`w2.<query_id>.<newest_ms>.<expiry_ms>`, opaque
  to the agent; a cursor from another search is refused), at most 10 per
  call. A poll with a cursor is a long poll: it re-reads the search until a
  new sighting arrives or `wait_seconds` (default 30, max 120, capped by
  `DEFAULT_WAIT_SECONDS` and the expiry) runs out, sending MCP progress
  notifications meanwhile. When `GET /search/refresh-config` reports
  auto-refresh disabled, nothing new can arrive: the poll returns at once with
  an `error` pointing at `vss_get_search refresh=true`. The argument ranges
  are in the tool's input schema, so out-of-range values are refused before
  the tool runs. Expiry (`duration_minutes`, default 30) is set only by a
  call without `cursor`, so repeating it on polls does not extend the watch.
  A per-process asyncio timer (`Deps.watch_timers`) unwatches the search at
  the expiry even if the agent never polls again; a restart drops the timer,
  and the next poll sets it again or, once expired, unwatches and returns
  `watch: false`. `vss_stop_watch` cancels the timer and unwatches.
- **Live cameras.** The stream tools wrap `/streams` (`GET`, `POST`,
  `POST /streams/batch`, `PATCH /{id}`, `DELETE /{id}` without purge) and are
  registered only with `imageSearchEnabled`. Every URL, name and error is
  credential-redacted. Every hit carries the segment's camera `tags` (from
  `metadata.tags`, else `video_metadata.tags`). Live hits carry `source`,
  `stream_id`, `observed_at` and `raw_score`; their gateway-relative segment URL is prefixed with the
  datastore URL. `stream_ids` on search and watch is a post-filter on the
  ranked hits.
- **Timeline.** `observed_at`/`time_source` come from Pipeline Manager's
  `observedAt`/`timeSource` on each result: `live` is the segment epoch from
  `media_path` plus the frame offset, `upload` is the video's `createdAt`
  plus the offset. Against an older Pipeline Manager only live hits are
  dated, from `media_path`. `sort` (`newest`/`oldest`) on `vss_search_video`
  and `vss_get_search` reorders the hits after the `limit` cap, undated hits
  last, and is echoed as `sort`.
- **Minimum peak score.** `min_peak_score` (0-1) on `vss_search_video` and
  `vss_get_search` is sent as `minPeakScore`; unlike
  `stream_ids` it filters at retrieval, so the ranked hits are the best ones
  above it. Omitted means the search's saved value, or for a new search the
  deployment default: the saved `searchMinPeakScore` setting
  (`/app/settings`), falling back to `SEARCH_MIN_PEAK_SCORE` (0 = off). It is saved on
  the query, so every refresh of a watched search is gated by it; the watch
  result echoes it as `min_peak_score`.
- **Hits locate their best frame.** A hit's `frame` is the search backend's
  `best_frame_info` cut down to what `GET /frames` takes (`video_id`,
  `timestamp`, `bucket_name`, `media_path` for live streams, `crop_bbox` for
  detected objects); `label` names the detected object. `vss_get_media_frame`
  passes those to `GET /frames?format=json` and returns the JPEG as MCP image
  content plus the frame metadata. Live-stream hits always carry
  `bucket_name` with `media_path`, and the tool rejects `media_path`
  without it rather than guess the bucket.
- **Indexing path is chosen for you.** When a frame-embedding index is
  deployed (dual or search-only mode; `imageSearchEnabled` in
  `/app/features`), the standalone frame-embedding endpoint
  (`POST /videos/search-embeddings/{id}`) is used — fast, and independent of
  summary. Otherwise (unified mode), summarizing populates the index instead,
  since the frame-embedding endpoint targets the wrong model there. Override
  with `VSS_INDEX_STRATEGY`. There is no batch tool.
- **`indexed` comes from the video row, and only when search is enabled.**
  `true` if `searchEmbeddings` or `textEmbeddings` is set, `false` if one is
  explicitly unset, `null` if neither is reported. The field (and
  `videos_indexed`/`videos_index_unknown` on `vss_get_deployment_info`) is
  absent entirely in a summary-only deployment, which has no search index.
  Pipeline Manager writes these flags when frame embeddings (single or batch)
  or summary-caption embeddings finish; videos embedded before that tracking
  existed stay `null`. Do not re-index just because the value is `null`.
- **Search hits carry a reachable `url`** under
  `http://<VSS_IP>:<APP_HOST_PORT>/datastore`, with `start_s`/`end_s`/`seek_s`
  in seconds. Search hits, captions and summaries are never truncated; only
  listing tools (videos, tags, searches, cameras) are trimmed to an
  8,000-byte budget (`truncated: true`).
- **Time filters are absolute.** `start` and `end` are ISO-8601 and both are
  required. The agent resolves "last 2 hours" using `server_time_utc` from
  `vss_get_deployment_info`.
- **Resources are dated snapshots; tools are live.** `vss://deployment`,
  `vss://videos` and `vss://tags` return the matching tool's JSON plus
  `as_of` (read time, UTC) and `refresh_with` (the tool that re-reads it).
  Clients usually attach a resource once, and the stateless server sends no
  change notifications, so after an upload or index call the tool rather than
  trusting attached context. `vss://deployment` omits `server_time_utc` so a
  frozen clock never skews a time range. `vss://search-patterns` is static.
- **No single-video search tool.** Search library-wide and filter hits by
  `video_id`.
- **Errors.** Backend failures return `isError` results with an actionable
  message. Unexpected internal errors are masked.

## Image search (claim-check)

```bash
HOST=http://<VSS_IP>:12345
curl -s -X POST "$HOST/manager/search/images" -F image=@query.jpg
# -> {"imageId":"<uuid>.jpg","imageUrl":"http://<host>/datastore/<bucket>/search-images/<uuid>.jpg",
#     "imagePath":"/datastore/<bucket>/search-images/<uuid>.jpg", ...}
```

Pass `imageUrl` (or `imagePath`/`imageId`) as `image` to `vss_search_video`.
`is_image_reference()` in `clients/vss.py` recognises it and sends
`{"imageUrl": ...}`. Pipeline Manager ignores the host and only accepts paths in
its own bucket under `search-images/`. The host in `imageUrl` comes from
`PM_PUBLIC_BASE_URL` (set by `scripts/deploy.sh`) or the request's forwarded host.

| Status | Cause |
|---|---|
| 400 | Image search not enabled in this mode, both `query` and `image` given, or a URL outside the upload bucket |
| 404 | The uploaded image was deleted or never existed |
| 413 / 415 | Upload over 2 MB, or not jpg/jpeg/png/webp |
| 422 | Stored bytes do not match the file extension |

## Common failure modes

| Symptom | Cause and fix |
|---|---|
| Container restarts in a loop, log says to set `HOST_IP` | `HOST_IP` unset. Export it or pass it on the `up` command |
| Startup fails reaching `/manager/app/features` | VSS is not up, or `VSS_IP`/`APP_HOST_PORT` are wrong. Check `curl http://<VSS_IP>:12345/manager/health` |
| Inspector shows a corporate proxy error page | Proxy injected by Docker. Node matches `no_proxy` by exact host, not by CIDR; `mcp/compose.yaml` already adds `mcp-server` and `HOST_IP` |
| Inspector returns 403 on connect | Browser origin not in `ALLOWED_ORIGINS`. Browse at `http://localhost:6274` or `http://127.0.0.1:6274` on `INSPECTOR_PORT` |
| "Add Server" fails with `crypto.randomUUID is not a function` | Inspector was opened from `http://<HOST_IP>:6274` (plain HTTP, non-localhost host) -- not a secure context, so the browser hides `crypto.randomUUID()`. Browse to `http://localhost:6274` instead; from a different machine, `ssh -L 6274:localhost:6274 <user>@<host-ip>` and browse to `localhost` there. The target MCP server is not at fault |
| Search tools missing | Search feature off, or the server started before the mode changed. Restart it |
| `--remove-orphans` took VSS down | Never use it with the MCP-only compose file set. `scripts/deploy.sh` sets `COMPOSE_IGNORE_ORPHANS=true` instead |

## Inspector settings (`mcp/compose.yaml`)

Use a separate Compose project and host ports so the standalone services
can run alongside the VSS stack's `mcp-server` service.
`mcp-inspector` alone is enough to debug that deployment's MCP server at
`http://<HOST_IP>:<APP_HOST_PORT>/mcp`; the optional `mcp-server` service here
is only for exercising an uncommitted code change.

| Variable | Default |
|---|---|
| `MCP_HOST_PORT` | `8001` (optional dev build only; the VSS stack's own server is not published on the host) |
| `MCP_LOG_LEVEL` | `DEBUG` |
| `INSPECTOR_PORT` | `6274` |
| `INSPECTOR_BIND_ADDRESS` | `0.0.0.0` (set `127.0.0.1` for loopback only) |
| `INSPECTOR_TAG` | `2.10.0` |
| `DANGEROUSLY_OMIT_AUTH` | `false` (set `true` to skip the logged `Auth token`, trusted networks only) |
| `MCP_INSPECTOR_API_TOKEN` | generated per launch |
