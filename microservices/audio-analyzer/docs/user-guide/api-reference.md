# API Reference

Base URL: `http://127.0.0.1:8010` (default).

All endpoints return JSON unless noted. The transcription endpoints also set
the `X-Session-ID` response header; clients that want multi-upload sessions
should read it and pass it back as the `session_id` form field.

## `GET /health`

Liveness probe.

Response:

```json
{"status": "ok"}
```

## `GET /devices`

Returns detected ALSA capture devices in `hw:<card>,<device>` format.

## `GET /metrics`

Returns Prometheus text from the service itself. Scrape it directly or point
an optional collector such as Prometheus or Telegraf at the same URL. Startup
and transcription require no Metrics Manager, collector configuration, or
connection to a collector. If an older image does not expose this endpoint,
keep using the inference API and treat the metrics as unavailable.

```bash
curl --noproxy '*' -fsS http://127.0.0.1:8010/metrics
```

Use the port mapped by your deployment if it differs from the default. Send
a successful request before looking for timing samples. Scrapes do not count
themselves, and an unavailable collector or scrape does not block requests.

### Upload KPIs

These series still cover only `POST /v1/audio/transcriptions` (both buffered
and SSE), not NDJSON, VSS, Realtime or startup warm-up.

| Series                                  | Type      | Meaning                                                                             |
| --------------------------------------- | --------- | ----------------------------------------------------------------------------------- |
| `audio_analyzer_inference_seconds`      | histogram | ASR model time for one request, summed over its audio chunks                        |
| `audio_analyzer_audio_duration_seconds` | histogram | Decoded audio length of one request (samples ÷ sample rate), summed over its chunks |
| `audio_analyzer_queue_wait_seconds`     | histogram | Time one request waited for the ASR backend lock, summed over its chunks            |
| `audio_analyzer_requests_total`         | counter   | Requests by `outcome`: `ok`, `error`, `timeout`                                     |
| `audio_analyzer_requests_in_flight`     | gauge     | Requests being transcribed now                                                      |

Labels: `model` (configured ASR model), `device` (resolved ASR device, for
example `CPU`, `GPU`, `NPU`), `precision` (configured `weight_format`, or
`default`), and `outcome` on the counter only.

- Each request is counted once. Rejected requests (`4xx`, including `422`) are
  not counted. Server failures, including a stream that fails after HTTP 200,
  count as `error`. A transcript with no speech counts as `ok`. A client that
  disconnects before a stream finishes is not counted; a disconnect while the
  final `[DONE]` frame is written counts as `ok`, since the full transcript was
  already sent. No timeout is enforced,
  so `timeout` stays `0`.
- Histograms are observed only for `ok` requests. Service speed (RTFx) is
  `audio_analyzer_audio_duration_seconds_sum` divided by
  `audio_analyzer_inference_seconds_sum`. Both histograms are exported from
  the same completed requests.
- Inference time measures native recognition: `generate()` for OpenVINO
  GenAI Whisper, the encoder and decoder for legacy OpenVINO Whisper,
  `transcribe()` for `openai` and `whispercpp` Whisper (including file
  decoding), and `generate()` for FunASR Paraformer (including its built-in
  VAD and punctuation). The service's chunking and transcript formatting
  are excluded.
- Audio duration is the decoded sample count for OpenVINO and OpenVINO GenAI.
  For `openai`, `whispercpp` and `funasr` it is the chunk length.
- `audio_analyzer_queue_wait_seconds` exists only for providers with a
  transcribe lock (`openvino` in either mode, and `openai`). It is absent,
  not zero, for `whispercpp` and `funasr`.
- Values are cumulative since the process started.
- `GET /v1/performance` is unchanged and still reports only the last ASR call.

### Operation and stage metrics

All names in the following tables carry the `audio_analyzer_` prefix.

| Series | Type and unit | Population and boundaries |
|---|---|---|
| `operations_total` | Counter, operations | One terminal outcome per HTTP request, accepted Realtime connection, preview or commit. Labels: `operation`, `mode`, `outcome`, `reason`. |
| `operations_in_flight` | Gauge, operations | Active operations by `operation` and `mode`. |
| `operation_seconds` | Histogram, seconds | HTTP route entry through the successful final ASGI body send, or request unwind on error/disconnect; includes validation, persistence and server-side delivery. Realtime connections: accept through close/disconnect and cleanup. Previews and commits: dispatch or trigger through successful nonempty preview/final transcript send only. |
| `first_text_seconds` | Histogram, seconds | For SSE and NDJSON only: validation passed to the successful send of the first nonempty text delta/chunk. Empty streams or streams interrupted before that send do not have a sample. |
| `stage_seconds` | Histogram, seconds | One observation per actual stage call: MinIO download/upload, Realtime in-flight preview join, diarization or sentiment. Labels: `operation`, `mode`, `stage`, `outcome`. No samples for unused stages. |

| Operation | Mode | Routes or events |
|---|---|---|
| `upload` | `buffered`, `sse`, `ndjson` | `/v1/audio/transcriptions` (buffered includes JSON, text and subtitles); `/v1/audio/transcriptions/stream` (NDJSON). |
| `vss_transcription` | `file`, `minio` | `/transcriptions` and `/api/v1/transcriptions` share the same operation. Local persistence and MinIO delivery are part of the operation; a failed write/upload does not remove previously observed decode work. |
| `realtime_connection` | `websocket` | `/v1/realtime` connections. Session updates and buffer clears are not measured. |
| `realtime_preview` | `trailing`, `full` | Preview requests classified by effective mode, not the unvalidated `full` flag. |
| `realtime_commit` | `manual`, `vad`, `max_duration`, `session_close` | Explicit commits, server VAD, safety limit and close flush. The `_low_latency` suffix identifies the effective low-latency path. |

HTTP uploads initially use `unresolved` when their mode cannot yet be
determined (e.g. validation fails before form binding). HTTP errors include
late stream errors after HTTP 200; incomplete streams are not successes.
Successful Realtime reuse is `reused` (`cached_preview` or `joined_preview`);
a commit whose own utterance has no text is `empty` (even though its
completed event repeats the earlier session transcript), and `silence`
identifies a hinted no-decode path. Skipped, superseded, cancelled and failed work has no
Realtime text latency observation. Text and completion latency measure
server-side sends, not client receipt or model time-to-first-token.

### Native ASR compute metrics

These series describe actual native calls on all transcription paths, even
when the transcript is later discarded or not delivered. The labels are
`operation`, `mode`, `pool` (`preview`/`final`), `provider`, `runtime`, `model`,
`device` and `precision`. They use configured or resolved backend values,
never client identifiers, file paths or text. Warm-up, cached results and
other no-decode paths create no native samples.

| Series | Type and unit | Population and boundaries |
|---|---|---|
| `native_decode_attempts_total` | Counter, calls | Native call returns or raises, with `outcome=ok` or `error`. Preparation failures before invocation are not attempts. A native error can coexist with a successful operation (for example a failed preview followed by a successful final decode). |
| `native_inference_seconds` + `native_audio_seconds` | Paired histograms, seconds | One native timing and one input-audio timing for the same successful call. When actual audio length is unavailable, the pair is absent, not zero. |
| `native_decode_queue_seconds` | Histogram, seconds | Measured backend lock acquisition time per attempt for OpenAI Whisper and both OpenVINO Whisper runtimes, including failed attempts. Not applicable to whisper.cpp or FunASR. Realtime preview joins are a separate operation stage, not backend lock wait. |

OpenVINO GenAI Whisper times `generate()` with its decoded input samples;
legacy OpenVINO times its encoder/decoder loop and reports input capped at
the model window, excluding synthetic padding. File-based OpenAI Whisper,
whisper.cpp and FunASR Paraformer use the prepared PCM WAV length. Their native
time includes work done inside `transcribe()` or `generate()`, including
internal audio loading and any built-in VAD or punctuation; backend-internal
speech-frame counts are not exposed. The stage metrics are independent of ASR.

Use the same label filters on both halves of compute RTFx, for example:

```promql
sum(rate(audio_analyzer_native_audio_seconds_sum{pool="preview"}[5m]))
/
sum(rate(audio_analyzer_native_inference_seconds_sum{pool="preview"}[5m]))
```

This is audio processed per inference second, including repeated preview
audio. It is not unique user audio throughput or the per-upload RTFx.

## `POST /v1/audio/transcriptions`

OpenAI-compatible transcription endpoint that returns a single response.

Form fields:

| Field             | Required | Description                                                                 |
| ----------------- | -------- | --------------------------------------------------------------------------- |
| `file`            | Yes      | Audio upload.                                                               |
| `model`           | No       | Accepted value is `whisper-1`.                                              |
| `session_id`      | No       | Reuse to continue an existing session.                                      |
| `language`        | No       | Language hint passed to the ASR backend.                                    |
| `prompt`          | No       | Accepted but currently ignored.                                             |
| `response_format` | No       | One of `json`, `text`, `verbose_json`, `srt`, `vtt`.                        |
| `temperature`     | No       | Decoding temperature.                                                       |
| `stream`          | No       | `true` streams the result as OpenAI-compatible SSE (see below).             |
| `speaker_scope_id`| No       | Stable key that keeps speaker enrollment across utterances of one conversation. |
| `diarization`     | No       | Narrowing override: `false` disables diarization for this request. Cannot enable it when `models.asr.diarization` is `false`. |
| `diarization_mode`| No       | `chunk` (default, per ASR chunk with primary-speaker lock-on) or `file` (one pass over the whole upload). See [Speaker options](#speaker-options). |
| `num_speakers`, `min_speakers`, `max_speakers` | No | Speaker count for `diarization_mode=file` (1-20). Use `num_speakers` or the bounds, not both. |
| `speaker_profiles`| No       | JSON array of known voices, `[{"label": "Doctor", "embedding": [...]}]`, from `POST /v1/audio/speaker-embedding`. |
| `unknown_speaker_label` | No | `speaker_label` of speakers that match no profile, such as `Patient`. |
| `speaker_match_threshold` | No | Cosine similarity (0-1) a speaker needs to take a profile's label. Defaults to `models.diarization.speaker_match_threshold` (0.5). |

The optional `device` field accepts `CPU`, `GPU`, or `NPU`. When omitted, it
uses the service configuration.

The `language` hint is forwarded to the ASR backend unchanged, except when the
configured model is an English-only Whisper checkpoint (a `.en` suffix, such as
`distil-small.en`). Those checkpoints have no language token at all and reject
any hint, so the service drops it for them only — multilingual deployments
always receive the caller's `language`. `language=auto` (or an empty value)
lets Whisper detect the language; the OpenVINO GenAI backend then reports the
detected code in `language`. The default is still `en`.

FunASR Paraformer models use the language of the configured model.
`paraformer-en` predicts no sentence timestamps: each audio chunk's text
becomes one segment spanning that chunk, so subtitles (SRT/VTT, VSS
`include_timestamps`) and diarization get coarse chunk-level timings.

Example:

```bash
curl --noproxy '*' \
  -F file=@question_store_hours.wav \
  -F response_format=verbose_json \
  http://127.0.0.1:8010/v1/audio/transcriptions
```

If `session_id` is omitted, the service creates one and returns it in
`X-Session-ID`. Reusing that value with another upload continues the same
session and appends transcript state.

### Streaming with `stream=true` (OpenAI-compatible SSE)

Setting `stream=true` returns `text/event-stream` instead of a single JSON
body, emitting the event shape OpenAI documents for this endpoint — so
official OpenAI SDKs can consume it directly.

| Event | Meaning |
| ----- | ------- |
| `transcript.text.delta` | Incremental text for a transcribed chunk (`delta` field). |
| `transcript.text.done` | Final event with the complete `text`, plus `language`, `duration`, and `sentiment_summary` when available. |
| `[DONE]` | Stream terminator sentinel. |

```bash
curl --noproxy '*' -N \
  -F file=@question_store_hours.wav \
  -F stream=true \
  http://127.0.0.1:8010/v1/audio/transcriptions
```

```text
data: {"type": "transcript.text.delta", "delta": "Hello, what time do you open?"}

data: {"type": "transcript.text.done", "text": "Hello, what time do you open?", "language": "en", "duration": 2.4}

data: [DONE]
```

`stream=true` requires `response_format` to be `json` or `verbose_json`;
other formats return HTTP 400.

The optional `device` applies to both single-response and `stream=true`
requests on this endpoint. It controls ASR inference only. Diarization, when
enabled, continues to use `models.diarization.device`.

### Speaker options

With `models.asr.diarization: true`, `verbose_json` segments carry `speaker`
and `is_primary`. By default (`diarization_mode=chunk`) each ASR chunk is
diarized on its own and `is_primary` marks the voice that spoke first in the
session, which suits a kiosk with one customer. Requests that set none of the
fields below keep exactly that behaviour.

For a recorded conversation (for example a doctor and a patient):

- `diarization_mode=file` diarizes the whole upload once, alongside
  transcription, so `speaker` (`SPEAKER_00`, `SPEAKER_01`, ...) means the same
  person throughout the file. Chunk events are emitted once diarization ends.
  Pass `num_speakers` when it is known.
- `speaker_profiles` names known voices. Each diarized speaker is compared with
  the profiles (cosine similarity of the voice embeddings); labels are assigned
  one-to-one, best match first, at or above `speaker_match_threshold`. Several
  profiles may share a label (more than one sample of one person). Matching also
  works in `chunk` mode (per chunk) unless `models.diarization.voice_enrollment_enabled`
  is set.
- Segments then carry `speaker_label` (the profile label, or
  `unknown_speaker_label`) and `speaker_similarity`. In `file` mode,
  `is_primary` marks the first profile's speaker, and the response has a
  `speakers` summary: `[{"speaker", "duration", "speaker_label", "speaker_similarity"}]`.

These fields need diarization; otherwise the request returns HTTP 400. Realtime
and VSS endpoints always use `chunk` mode. `models.diarization.mode: file`
makes `file` the default of this endpoint.

```bash
# 1. Enrol: a few seconds of the doctor alone
curl --noproxy '*' -F file=@doctor_sample.wav http://127.0.0.1:8010/v1/audio/speaker-embedding
# {"object": "speaker.embedding", "model": "pyannote/speaker-diarization-community-1", "dim": 256, "duration": 9.0, "embedding": [...]}

# 2. Transcribe a consultation
curl --noproxy '*' \
  -F file=@consultation.wav -F response_format=verbose_json \
  -F diarization_mode=file -F num_speakers=2 \
  -F 'speaker_profiles=[{"label": "Doctor", "embedding": [...]}]' \
  -F unknown_speaker_label=Patient \
  http://127.0.0.1:8010/v1/audio/transcriptions
```

## `POST /v1/audio/speaker-embedding`

Returns the voice embedding of a one-speaker sample (at least 1 s; a few
seconds of clear speech work best) for `speaker_profiles`. It uses the
configured diarization model, so it needs `models.asr.diarization: true`
(otherwise HTTP 400). HTTP 422 means no speech was found.

The service keeps nothing: the sample is deleted once the embedding is
computed. Store the embedding on the client side; it is biometric data. An
embedding is only comparable with the same diarization model (`model`, `dim`).

## `POST /v1/audio/transcriptions/stream`

Streaming transcription endpoint that emits NDJSON events.
This endpoint uses the service-configured ASR device and does not accept a
per-request device override.

Form fields:

| Field         | Required | Description                            |
| ------------- | -------- | -------------------------------------- |
| `file`        | Yes      | Audio upload.                          |
| `session_id`  | No       | Reuse to continue an existing session. |
| `language`    | No       | Language hint.                         |
| `temperature` | No       | Decoding temperature.                  |

Event types:

- `transcription.chunk` — Emitted as each audio chunk is transcribed.
- `transcription.completed` — Emitted once, when the upload is fully
  processed.

Example:

```bash
curl --noproxy '*' \
  -F file=@question_store_hours.wav \
  http://127.0.0.1:8010/v1/audio/transcriptions/stream
```

## `WS /v1/realtime`

Continuous, live audio streaming transcription over WebSocket, shaped after
OpenAI's Realtime transcription API. Unlike the HTTP endpoints (which take a
finite upload), this accepts an open-ended audio feed and returns transcripts
utterance by utterance.

Connect to `ws://<host>:8010/v1/realtime?intent=transcription`.

Query parameters:

| Parameter    | Required | Description                                            |
| ------------ | -------- | ------------------------------------------------------ |
| `intent`     | No       | Must be `transcription` (default).                     |
| `session_id` | No       | Reuse to continue an existing session.                 |
| `language`   | No       | Language hint passed to the ASR backend.               |

Audio must be **PCM16** (signed 16-bit little-endian), mono, base64-encoded.
The default sample rate is 16000 Hz; change it with `session.update`. No
resampling is done in the socket layer — downstream ffmpeg/Whisper handle it.

### Client → server events

| Event | Payload |
| ----- | ------- |
| `session.update` | `{"session": {...}}` — set `sample_rate`, `input_audio_transcription.language`, `turn_detection`, `speaker_scope_id`, `diarization`, or `low_latency`. |
| `input_audio_buffer.append` | `{"audio": "<base64 pcm16>"}` |
| `input_audio_buffer.commit` | Force-close the current utterance and transcribe it. |
| `input_audio_buffer.preview` | Transcribe the trailing ~2 s of buffered audio **without** clearing the buffer or persisting anything. Best-effort progress signal only. |
| `input_audio_buffer.clear` | Discard buffered audio. |
| `session.close` | Flush the buffer and close the socket. |

### Server → client events

| Event | Meaning |
| ----- | ------- |
| `transcription_session.created` / `.updated` | Current session configuration. |
| `input_audio_buffer.speech_started` / `.speech_stopped` | Server VAD detected the start/end of speech. |
| `input_audio_buffer.committed` | An utterance was closed and is being transcribed. |
| `input_audio_buffer.cleared` | Buffer discarded. |
| `conversation.item.input_audio_transcription.delta` | Incremental transcript text for an utterance. |
| `conversation.item.input_audio_transcription.completed` | Final `transcript` for the utterance (plus `language`, `sentiment_summary` when available) and a monotonic `sequence`. |
| `conversation.item.input_audio_transcription.preview` | Response to `input_audio_buffer.preview`: a throwaway `transcript` plus a monotonic `sequence`. May begin mid-word — never treat it as final. |
| `error` | `{"error": {"type": ..., "message": ...}}` |

### Turn detection (VAD)

By default the server splits the stream using energy-based VAD:

```json
{"type": "session.update",
 "session": {"turn_detection": {"type": "server_vad",
                                "threshold": 0.02,
                                "silence_duration_ms": 500,
                                "prefix_padding_ms": 300}}}
```

`threshold` is **normalized RMS in 0..1** (not a VAD probability). Lower it
for quiet audio; raise it for noisy environments. Set `"turn_detection": null`
to disable VAD and control boundaries yourself with
`input_audio_buffer.commit`.

Limits: 5 MB per `append` message, and any single utterance is force-committed
at 120 seconds.

### Previews

`input_audio_buffer.preview` gives a low-latency progress snapshot while the
speaker is still talking. It is deliberately cheap and deliberately lossy:

- Only the trailing ~2 s of the buffer is decoded, so the cost of a preview
  does not grow with utterance length.
- The cut is a plain time boundary, not a VAD boundary — a preview can begin
  mid-word.
- Nothing is persisted: previews never write `session_state.json` and never
  affect the transcript produced by a real commit.
- A preview never delays a real commit. The preview decode runs as a
  background task, so the server keeps reading from the socket while it is in
  progress, and it holds the session lock only long enough to copy the
  trailing audio out of the buffer. A `input_audio_buffer.commit` sent during
  a preview is therefore processed immediately rather than queued behind it.
  A preview is additionally skipped outright if a commit is already decoding,
  or if an earlier preview has not finished.
- Because previews are concurrent, a preview event may arrive interleaved with
  commit events. Match events by `type`, and use `sequence` for preview
  ordering, rather than assuming a fixed arrival order.
- A pending preview is cancelled when the socket closes, so no preview event
  arrives after `session.close`.
- A preview whose decode finishes after a commit landed is discarded rather
  than sent, so a stale snapshot never arrives after the final transcript for
  the same audio. Preview `sequence` numbers may therefore have gaps.
- Previews can be routed to a different ASR model/device via
  `models.asr.preview` in `config.yaml` (by default they reuse the main ASR
  configuration).

### Low-latency mode

Low-latency mode lets a commit return without a second decode. It is off by
default. A client turns it on per session:

```json
{"type": "session.update",
 "session": {"low_latency": {"enabled": true}}}
```

With the mode on:

- `input_audio_buffer.preview` with `"full": true` decodes the whole buffer
  since the last commit, not the trailing ~2 s. Send it when your VAD sees
  speech stop. The preview event carries `"full": true`.
- `input_audio_buffer.commit` reuses the last full preview when it covers
  the commit's clip (see below). A commit that arrives while that preview is
  still decoding waits for it. Otherwise the commit decodes as usual.
- Both events accept `"trailing_silence_ms"`: how much of the end of the
  buffer your VAD judged to be silence. Trailing silence is trimmed only when
  you send it. The clip then ends `trailing_silence_keep_ms` after the end of
  speech. Without it, the whole buffer is decoded.
- `low_latency.trailing_silence_keep_ms` (default 150, range 0 to 2000) sets
  how much silence after the end of speech is kept.
- A commit whose `trailing_silence_ms` covers the whole buffer is not decoded.
- A preview is reused only for audio since the same commit or clear, and
  only when it covers the commit's clip. That means the same clip end, or,
  when both events carry `trailing_silence_ms`, the same end of speech with
  some silence kept in the preview. In the second case the commit adds only
  audio its own hint calls silence. This covers a preview sent on the first
  silent frame, before `trailing_silence_keep_ms` of silence exists.
- The commit appends to the persisted session transcript as with the mode
  off. The session duration advances by the full buffer length, so later
  segment offsets match the mode-off path.

The mode applies only when diarization and sentiment are off and the preview
pool runs the same model on the same device as the final pool. Otherwise
every event behaves as with the mode off.

`transcription_session.created` and `.updated` report the effective state in
`low_latency.enabled`. It is `true` only when the mode is in use. A session
that asked for the mode on a deployment where it cannot apply sees `false`.

A complete, runnable client example is in the
[Get Started guide](./get-started.md#verify-continuous-audio-streaming-websocket).

## Sessions

A session is identified by `session_id` and corresponds to the directory
`storage/<session_id>/`. The same id can be reused across multiple uploads to
append transcript state and (when sentiment is enabled) update the
session-level sentiment summary.

## VSS (Video Search & Summarization) compatibility

These endpoints match the contract used by VSS's `pipeline-manager`
(`sample-applications/video-search-and-summarization` in a previous Edge AI
Libraries release) and are not OpenAI-compatible.

**Route prefix.** VSS builds request URLs as `<AUDIO_HOST>/api/v1/<endpoint>`,
so these routes are served **both** unprefixed (`/models`, `/transcriptions`,
`/health`) and under `/api/v1` (`/api/v1/models`, `/api/v1/transcriptions`,
`/api/v1/health`). Both forms are identical; use `/api/v1` for VSS.

**Listen port.** VSS's Compose expects this service on container port `8000`,
while the standalone default is `8010`. Override it with the
`AUDIO_ANALYZER_SERVER_PORT` environment variable rather than editing the
image.

### `GET /models`

Lists ASR model(s) available for `POST /transcriptions`. This service
currently transcribes with a single configured model (`models.asr.name` in
`config.yaml`), so the response always contains exactly one entry.

```json
{
  "models": [{"model_id": "whisper-base", "display_name": "whisper-base", "description": "openai provider on CPU"}],
  "default_model": "whisper-base"
}
```

### `POST /transcriptions`

Accepts either a direct file upload **or** a MinIO source, but not both.

Form fields:

| Field                 | Required                        | Description                                                        |
| --------------------- | -------------------------------- | ------------------------------------------------------------------- |
| `file`                | If not using MinIO source        | Video/audio upload.                                                 |
| `minio_bucket`        | If not uploading a file          | MinIO bucket containing the source video.                           |
| `video_id`            | If not uploading a file          | Prefix/ID of the video object within the bucket.                    |
| `video_name`          | If not uploading a file          | Name of the video object within the bucket.                         |
| `device`              | No                               | `CPU`, `GPU`, or `NPU` — overrides `models.asr.device` for this request only. Validated against the configured ASR provider; an unsupported/incompatible value returns HTTP 400. |
| `model_name`          | No                               | Must match the single configured ASR model (see `GET /models`) if supplied; a mismatched value returns HTTP 400. |
| `include_timestamps`  | No                               | `true` (VSS default) uploads the transcript as **SRT**; `false` uploads plain text. |
| `language`            | No (query param)                 | Language hint passed to the ASR backend.                            |

When a MinIO source is used, the service downloads the video from that
bucket, transcribes it, and uploads the resulting transcript back into the
**same bucket** at `{video_id}/{video_name-stem}.{srt|txt}` — this mirrors how
VSS reads the transcript directly from MinIO rather than through this API.
The extension follows `include_timestamps`: VSS sends `true` and parses the
object as SRT, so the default output is a valid SRT subtitle file.
MinIO connection details are configured via `minio.endpoint` /
`minio.access_key` / `minio.secret_key` / `minio.secure` in `config.yaml`
(or `AUDIO_ANALYZER__MINIO__*` env vars). If `minio.endpoint` is empty and a
MinIO source is requested, the endpoint returns `503`.

Response:

```json
{
  "status": "completed",
  "message": "Transcription completed successfully",
  "job_id": "20260720-123456-ab12",
  "transcript_path": "minio://my-bucket/video-1/clip.srt",
  "video_name": "clip.mp4",
  "video_duration": 45.2
}
```

A failed transcription returns **HTTP 500** with `"status": "failed"` in the
body (not HTTP 200) so that callers checking only the HTTP status code still
detect the failure.

Example (MinIO source):

```bash
curl --noproxy '*' \
  -F minio_bucket=my-bucket \
  -F video_id=video-1 \
  -F video_name=clip.mp4 \
  http://127.0.0.1:8010/transcriptions
```

## Supporting Resources

- Startup and deployment guides:
  - [Get Started](./get-started.md)
  - [Run with Docker](./get-started/run-container.md)
  - [Run on Host](./get-started/run-standalone.md)
- Configuration of ASR and sentiment backends:
  - [Configuration Guide](./get-started/configuration.md)
