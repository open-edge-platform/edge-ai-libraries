---
name: vss-api-client
description: Helps developers call the VSS API correctly for the video-search-and-summarization sample app, including the async upload/process/summary lifecycle and search service queries. Use when someone needs to call the VSS API, upload a video programmatically, poll for the summary, subscribe to processing progress, write an integration test against VSS, or query the search service.
---

# VSS API Client

Use this skill when writing clients or integration tests for the Video Search & Summarization (VSS) sample app. The API is asynchronous: uploading a video only creates a video record; summarization starts in a separate request; progress arrives over Socket.IO; final output is fetched from summary endpoints.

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
# in-repo it is .github/skills/vss-api-client. Works the same if the skill is installed standalone.
SKILL_DIR=".github/skills/vss-api-client"
APP_ROOT="$(bash "$SKILL_DIR/scripts/vss-bootstrap.sh")"
cd "$APP_ROOT"
```

Every command below assumes the working directory is this `APP_ROOT`. To pull
from a fork/branch or reuse a specific checkout dir, override `VSS_REPO_URL`,
`VSS_REPO_BRANCH`, or `VSS_CLONE_DIR` before running it.

## Verified base URLs and prefixes

- Default external nginx URL: `http://<HOST_IP>:12345`
- Pipeline Manager through nginx: `http://<HOST_IP>:12345/manager`
- Pipeline Manager direct container host port: `http://<HOST_IP>:3001` (`PM_HOST_PORT`)
- Search microservice direct URL: `http://<HOST_IP>:7890` (`VS_HOST_PORT`)
- Socket.IO progress path through nginx: `http://<HOST_IP>:12345` with Socket.IO `path: /ws/`

When using nginx, REST paths are prefixed with `/manager` (for example `/manager/videos`). Direct Pipeline Manager calls omit that prefix.

## Summary lifecycle: required order

1. Check service health/features: `GET /manager/health`, optionally `GET /manager/app/features`.
2. Upload the video: `POST /manager/videos` as `multipart/form-data` field `video`; optional `name` (trimmed, defaults to the original filename, max 255 chars) and comma-separated `tags`. Response contains `videoId`.
3. Start processing: `POST /manager/summary` with `videoId`, `title`, `sampling`, and `evam`. `sampling.frameOverlap` and `sampling.multiFrame` are optional (overlap falls back to saved `/app/settings`, then env; `multiFrame` is derived as `frameOverlap + samplingFrame`). Response contains `summaryPipelineId` (the summary `stateId`).
4. Subscribe to progress with Socket.IO: connect using `path: /ws/`, emit `join` with the `summaryPipelineId`, then listen for `summary:sync/{stateId}/status`, `/chunks`, `/frameSummary`, `/inferenceConfig`, `/summary`, and `/summaryStream`.
5. Poll/fetch final summary: `GET /manager/summary/{stateId}` for UI-shaped data, or `GET /manager/summary/{stateId}/raw` for raw state. Completion means `videoSummaryStatus: "complete"`; `summary` streams in while it is generated, so non-empty text alone may be partial. Statuses are `na`, `queued` (see `queuePosition`), `ready`, `inProgress`, `complete`, and `error`; `videoSummaryStatus` or `chunkingStatus` of `error` is terminal - report `lastError`.

Ordering matters because `/videos` does not start summarization. The `summaryPipelineId` returned by `/summary` is also the Socket.IO room name and the ID used by summary retrieval endpoints.

## Curl quick start

```bash
BASE=http://localhost:12345/manager

curl -f "$BASE/health"

VIDEO_ID=$(curl -sS -X POST "$BASE/videos" \
  -F "video=@./sample.mp4" \
  -F "name=Sample clip" \
  -F "tags=demo,api" | python3 -c 'import json,sys; print(json.load(sys.stdin)["videoId"])')

STATE_ID=$(curl -sS -X POST "$BASE/summary" \
  -H 'Content-Type: application/json' \
  -d "{\"videoId\":\"$VIDEO_ID\",\"title\":\"API smoke\",\"sampling\":{\"chunkDuration\":30,\"samplingFrame\":4,\"frameOverlap\":1,\"multiFrame\":5},\"evam\":{\"evamPipeline\":\"video_ingestion\"}}" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["summaryPipelineId"])')

curl -sS "$BASE/summary/$STATE_ID" | python3 -m json.tool
```

## Socket.IO progress snippet (JavaScript)

```js
import { io } from "socket.io-client";

const appUrl = "http://localhost:12345";
const stateId = process.env.STATE_ID;
const socket = io(appUrl, { path: "/ws/" });

socket.on("connect", () => socket.emit("join", stateId));
for (const suffix of ["status", "chunks", "frameSummary", "inferenceConfig", "summary", "summaryStream"]) {
  socket.on(`summary:sync/${stateId}/${suffix}`, (payload) => {
    console.log(suffix, payload);
  });
}
socket.on("search:update", (query) => console.log("search update", query.queryId));
socket.on("search:refreshed", ({ queryId, lastRefreshedAt }) => console.log("refreshed", queryId, lastRefreshedAt));
```

## Python REST snippet

```python
import json, urllib.request

base = "http://localhost:12345/manager"
body = {
    "videoId": "<videoId-from-POST-/videos>",
    "title": "Programmatic summary",
    "sampling": {"chunkDuration": 30, "samplingFrame": 4, "frameOverlap": 1, "multiFrame": 5},
    "evam": {"evamPipeline": "video_ingestion"},
}
req = urllib.request.Request(
    f"{base}/summary",
    data=json.dumps(body).encode(),
    headers={"Content-Type": "application/json"},
    method="POST",
)
print(json.load(urllib.request.urlopen(req)))  # {"summaryPipelineId": "..."}
```

## Search queries with time filters

Pipeline Manager one-off search:

```bash
curl -sS -X POST http://localhost:12345/manager/search/query \
  -H 'Content-Type: application/json' \
  -d '{"query":"person walking","tags":"demo,api","timeFilter":{"value":24,"unit":"hours"}}' \
  | python3 -m json.tool
```

Search by image (`make deploy-search`/`make deploy-dual` only). Upload the image once, then pass its
URL instead of `query`:

```bash
IMG=$(curl -sS -F image=@query.jpg http://localhost:12345/manager/search/images)
curl -sS -X POST http://localhost:12345/manager/search/query \
  -H 'Content-Type: application/json' \
  -d "{\"imageUrl\":\"$(echo "$IMG" | jq -r .imageUrl)\"}" | python3 -m json.tool
curl -sS -X DELETE "http://localhost:12345/manager/search/images/$(echo "$IMG" | jq -r .imageId)"
```

Only images stored by that upload endpoint are accepted; other URLs return 400.

Managed query lifecycle:

- `POST /manager/search` creates and runs a saved query.
- `GET /manager/search/{queryId}` fetches it.
- `POST /manager/search/{queryId}/refetch` reruns it, optionally with `{ "timeFilter": ... }`.
- `POST /manager/search/{queryId}/refetch` also takes `minPeakScore` (0-1), saved on the query.
- `PATCH /manager/search/{queryId}/watch` with `{ "watch": true }` enables watch updates; add `"minPeakScore": 0.3` to gate every watched refresh at that score (saved on the query; a changed value re-runs it). Out-of-range values return 400.
- `GET /manager/search/watched` lists watched queries.
- Each returned result carries `observedAt` (UTC), `timeSource` (`live` = camera capture time, `upload` = upload time + frame offset) and, for live hits, `streamId`; sort or group on these client-side for a timeline.

Direct search microservice (bypasses Pipeline Manager) accepts a list at `POST http://localhost:7890/query`:

```json
[{"query_id":"q1","query":"person walking","tags":["demo"],"time_filter":{"start":"2026-01-01T00:00:00Z","end":"2026-12-31T23:59:59Z"}}]
```

## More detail

See [references/api-lifecycle.md](references/api-lifecycle.md) for endpoint schemas, response shapes, and event names - including the live RTSP stream routes (`/streams`), the `streams:subscribe` / `streams:sync` websocket pair, and the map locations route (`GET /manager/geo/intersections`). Use [scripts/api_smoke.py](scripts/api_smoke.py) for a dependency-light smoke test.
