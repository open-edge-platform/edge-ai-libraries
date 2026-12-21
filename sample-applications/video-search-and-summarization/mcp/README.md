<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Video Search and Summarization MCP Server

The **MCP (Model Context Protocol) server** for the
[Video Search and Summarization (VSS)](https://github.com/open-edge-platform/edge-ai-libraries)
sample application. It exposes VSS as a set of tools for agents, and IDE extensions.

## Tools

The **Needs** column is what a deployment must have for the tool to exist at
all: at startup the server reads `GET /app/features` and registers only the
tools that deployment can serve.

Hits carry `observed_at` (ISO-8601 UTC) and `time_source`: `live` is a
camera's capture time, `upload` is the video's upload time plus the frame
offset. Every hit carries `tags`, the camera tags VSS indexed it with (a live
camera's footage has the stream's tags). Hits from a live camera also carry
`source: "live"` and `stream_id`.
`raw_score` is the absolute similarity; `score` is normalized so the top hit
is 1. `vss_search_video` and `vss_get_search` take `sort` (`relevance`,
`newest` or `oldest`), which reorders the returned top hits by `observed_at`.
`vss_remove_stream`
is the only tool that deletes anything, and is annotated destructive.

| Tool | Needs | Purpose |
|---|---|---|
| `vss_get_deployment_info` | — | Which features are on, how much of the library is indexed (search only), and where to upload a video |
| `vss_list_videos` | — | Library listing, each with an `indexed` flag (search only) |
| `vss_list_tags` | — | The tag vocabulary a filter has to be drawn from |
| `vss_resolve_video` | — | Turn "the warehouse clip" into a video id |
| `vss_index_video` | search | Make a video searchable (call once per video) |
| `vss_search_video` | search | Find moments across indexed videos and live cameras, by text query, by image, or by an earlier hit's `frame` (`from_hit`, to find the same-looking object), optionally kept to some cameras (`stream_ids`) or to strong matches (`min_peak_score`, 0-1); the search is saved in VSS's search history |
| `vss_get_search` | search | A saved search and its latest results, by `query_id`; `refresh=true` (or `start`/`end`/`min_peak_score`) re-runs it first |
| `vss_list_searches` | search | Saved searches (VSS search history), newest first; `watched_only` for active watches |
| `vss_watch_search` | search | Track someone or something live by watching a saved search (`query_id`, from `vss_search_video` or the VSS UI). The first call watches it and returns its current sightings and a `cursor`; each later call with that `cursor` waits up to `wait_seconds` (default 30) for new sightings and returns them with `last_seen` per camera. Each refresh searches the search's rolling window (5 minutes if it had none) and is gated by its saved `min_peak_score`. The watch stops by itself after `duration_minutes` (default 30), even if nobody calls again |
| `vss_stop_watch` | search | Stop watching a search; it stays in search history |
| `vss_get_media_frame` | search | The image of a search hit's best-matching frame, from the hit's `frame` locator; crops to the detected object when the hit has a `crop_bbox`. Returns the image inline plus a shareable `url`. Pass the `frame` object unchanged: for a live-camera hit `media_path` and `bucket_name` are required too, since `video_id` and `timestamp` alone only locate frames of uploaded videos |
| `vss_list_streams` | search | Registered RTSP cameras with state and ingest stats; filter by `state` or `tags` |
| `vss_get_stream` | search | One camera's state, stats and last error |
| `vss_add_stream` | search | Add one or more RTSP cameras (batch with `streams`); ingestion starts in the background |
| `vss_update_stream` | search | Pause/resume a camera or change its name, tags, frame interval or detection settings |
| `vss_remove_stream` | search | Stop and deregister cameras; their recorded footage and embeddings are kept (never purged) |
| `vss_summarize_video` | summary | Summarize a video and return only its final summary, in full (`final_summary=false` returns the timeline instead); sampling, Ingestion pipeline and audio are configurable; defaults are 18 s chunks / 6 frames (the Balanced preset, fixed here rather than read from saved settings), with overlap and Ingestion pipeline from `/app/config`. `video_input=true` summarizes the video in one pass through `POST /summary/video`, using the VLM's video modality to send each chunk as one short video (30 s chunks / 16 frames by default, `frame_width` 160-800 px); it needs a VLM server with video input, such as OVMS 2026.5 or later |
| `vss_get_video_summary_timeline` | summary | Full timeline (and final summary, if produced) of an already-summarized video |
| `vss_verify_summary_segments` | summary | Cross-check segment captions of an already-summarized video: re-caption the segments in a time range (`start_s`/`end_s`, at most 10) from the frames the run stored, through [`POST /summary/{stateId}/verify`](../docs/user-guide/api-reference.md#cross-checking-summary-segments), and return each new caption next to the stored one. `mode` `video` (default) sends a segment as one short video, `image` as separate images; `prompt` asks a specific question instead of the run's prompt; `include_transcript=false` leaves out the speech. Read-only: the summary is not changed |

**Uploading a video is not a tool.** Call `vss_get_deployment_info` for
`upload_url` (`http://<VSS_IP>:<APP_HOST_PORT>/manager/videos`); have the file
POSTed there — by the user or their own tooling, outside this server — as
`multipart/form-data` with field `video`, then pass the returned `videoId` to
`vss_index_video`.

The summary tools wait until the run completes, fails, or the wait budget
(`DEFAULT_WAIT_SECONDS` or `wait_seconds`) runs out. A run that Pipeline
Manager marks `error` returns at once with `completed=false`, `failed=true`,
and its `lastError` as `error`; a run still going when the budget ends
returns `completed=false` without `failed`.

## Quick start

**The MCP server runs with every VSS deployment.** It is a part of the VSS
deployment rather than a stack of its own — same Compose project, same
`vs_network`, same `.env` — and `make deploy-*` starts it along with everything
else. At startup it probes `GET /app/features` and registers only the tools
that deployment can serve.

[Configure the required credentials and models](../docs/user-guide/get-started.md#set-required-environment-variables)
for your mode before starting VSS.

```bash
cd sample-applications/video-search-and-summarization
make deploy-search   # or deploy-summary, deploy-dual, deploy-unified
make health-check
```

| Service | URL |
|---|---|
| MCP Server (via nginx gateway) | `http://<HOST_IP>:<APP_HOST_PORT>/mcp` (default port `12345`) |

Point any MCP client that supports the **Streamable HTTP** transport at that
URL, or use MCP Inspector as described next.

## Debugging with MCP Inspector

`make deploy-*` does not start MCP Inspector, but it can connect to the running
deployment's MCP server without stopping anything. From `mcp/`:

```bash
cd mcp
HOST_IP=<vss-host-ip> docker compose up -d mcp-inspector
```

Open Inspector at **`http://localhost:6274`** then choose **Streamable HTTP** and connect to
**`http://<HOST_IP>:<APP_HOST_PORT>/mcp`** (default `http://<HOST_IP>:12345/mcp`),
the running deployment's own MCP server.

If your browser runs on the host, use `http://localhost:6274` directly. If it runs elsewhere, tunnel instead of using the bare IP:

```bash
ssh -L 6274:localhost:6274 <user>@host-ip>
```

then open `http://localhost:6274` locally.

Inspector auth is on by default; find the session token with
`docker compose logs mcp-inspector`. Only set `DANGEROUSLY_OMIT_AUTH=true` on
a trusted, isolated network.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `VSS_IP` | `HOST_IP` | Host of the VSS gateway, reachable by your agent; a bare IP or hostname |
| `HOST_IP` | auto-detected by `make deploy-*` | This host's address; the fallback for `VSS_IP` and the host shown in the MCP URL |
| `APP_HOST_PORT` | `12345` | VSS gateway port |
| `MCP_HOST` / `MCP_PORT` / `MCP_PATH` | `0.0.0.0` / `8000` / `/mcp` | Listener (the VSS stack pins `8000` and `/mcp` to match the nginx route) |
| `REQUEST_TIMEOUT` | `60` | Per-HTTP-call timeout, seconds |
| `POLL_INTERVAL` | `5` | Delay between pipeline polls, seconds |
| `DEFAULT_WAIT_SECONDS` | `600` | Budget for tools that wait on a pipeline |
| `VSS_INDEX_STRATEGY` | `auto` | `auto`, `summary`, or `embeddings` |
| `LOG_LEVEL` | `INFO` | Python log level |

