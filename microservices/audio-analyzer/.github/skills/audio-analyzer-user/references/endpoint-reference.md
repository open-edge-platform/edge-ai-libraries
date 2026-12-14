<!-- SPDX-FileCopyrightText: (C) 2026 Intel Corporation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Endpoint Reference

Full request/response fields for every ingestion mode. Base URL:
`http://127.0.0.1:8010` (default).

---

## Table of Contents

- [GET /health](#get-health)
- [GET /devices](#get-devices)
- [GET /metrics](#get-metrics)
- [POST /v1/audio/transcriptions](#post-v1audiotranscriptions)
- [POST /v1/audio/transcriptions/stream](#post-v1audiotranscriptionsstream)
- [WS /v1/realtime](#ws-v1realtime)
- [Sessions](#sessions)

---

## `GET /health`

Liveness probe. Response: `{"status": "ok"}`

## `GET /devices`

Returns detected ALSA capture devices in `hw:<card>,<device>` format. Useful
only for host microphone discovery — not required for the realtime
WebSocket, which never captures audio itself.

---

## `GET /metrics`

Scrape the service directly; Metrics Manager is not required.

```bash
curl --noproxy '*' -fsS http://127.0.0.1:8010/metrics
```

Use the deployed port and make a successful transcription before checking for
timing samples. If `/metrics` is absent on an older image, report the metrics
as unavailable, not a transcription failure.

Operation metrics distinguish buffered, SSE and NDJSON uploads, VSS file
and MinIO delivery, and Realtime sessions, previews and commits.
`audio_analyzer_operation_seconds` measures through server-side completion;
`audio_analyzer_first_text_seconds` measures from accepted SSE/NDJSON upload
to the first nonempty text frame sent. Neither measures client receipt.
Realtime reuse, silence and dropped previews can finish without a decode.
Use the paired `audio_analyzer_native_audio_seconds` and
`audio_analyzer_native_inference_seconds` to measure compute, not unique
user audio; repeated preview work counts. Scrapes and startup warm-up are not
counted.

The legacy series below still measure only `POST /v1/audio/transcriptions`
(with and without `stream=true`):

- `audio_analyzer_inference_seconds` (histogram): time in the native
  recognition calls, summed over chunks, for OpenVINO Whisper (both
  modes), OpenAI Whisper, whisper.cpp, and FunASR Paraformer.
- `audio_analyzer_audio_duration_seconds` (histogram): decoded audio per
  request. RTFx = audio `_sum` ÷ inference `_sum`.
- `audio_analyzer_queue_wait_seconds` (histogram): wait for the backend lock
  (`openvino`, `openai` providers only; absent does not mean zero).
- `audio_analyzer_requests_total{outcome}` (counter): `ok`, `error`, `timeout`
  (always `0`, no timeout is enforced). 4xx rejections and streams the client
  leaves before `[DONE]` are not counted; a stream that fails after HTTP 200
  is `error`.
- `audio_analyzer_requests_in_flight` (gauge).

Labels: `model`, `device`, `precision` (`weight_format` or `default`),
`outcome`. Full definitions: `docs/user-guide/api-reference.md`.

---

## `POST /v1/audio/transcriptions`

OpenAI-compatible, returns a single response unless `stream=true`.

| Field | Required | Description |
|-------|----------|-------------|
| `file` | Yes | Audio upload |
| `model` | No | Only accepted value is `whisper-1` |
| `session_id` | No | Reuse to continue an existing session |
| `language` | No | Language hint passed to the ASR backend |
| `prompt` | No | Accepted but currently ignored |
| `response_format` | No | `json` \| `text` \| `verbose_json` \| `srt` \| `vtt` |
| `temperature` | No | Decoding temperature |
| `stream` | No | `true` → OpenAI-compatible SSE |
| `device` | No | `CPU` \| `GPU` \| `NPU` — overrides the service-configured ASR device for this request only; diarization device is unaffected |

```bash
curl --noproxy '*' \
  -F file=@question_store_hours.wav \
  -F response_format=verbose_json \
  http://127.0.0.1:8010/v1/audio/transcriptions
```

If `session_id` is omitted, the service creates one and returns it in the
`X-Session-ID` response header. Reusing that value on a later upload
continues the same session and appends transcript state.

### `stream=true` (OpenAI-compatible SSE)

Returns `text/event-stream`:

| Event | Meaning |
|-------|---------|
| `transcript.text.delta` | Incremental text for a transcribed chunk, in `delta` |
| `transcript.text.done` | Final event: full `text`, plus `language`, `duration`, `sentiment_summary` when enabled |
| `[DONE]` | Stream terminator sentinel |

```bash
curl --noproxy '*' -N \
  -F file=@question_store_hours.wav \
  -F stream=true \
  http://127.0.0.1:8010/v1/audio/transcriptions
```

Because the event shape matches what OpenAI documents for this endpoint,
official OpenAI SDKs work unmodified — point `base_url` at this service:

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8010/v1", api_key="not-used")

with open("question_store_hours.wav", "rb") as audio:
    stream = client.audio.transcriptions.create(
        model="whisper-1", file=audio, response_format="json", stream=True,
    )
    for event in stream:
        print(event)
```

> `stream=true` requires `response_format` to be `json` or `verbose_json`;
> `srt`, `vtt`, and `text` return HTTP 400 when combined with `stream=true`.

---

## `POST /v1/audio/transcriptions/stream`

NDJSON streaming variant. Uses the service-configured ASR device only — no
per-request `device` override on this endpoint.

| Field | Required | Description |
|-------|----------|-------------|
| `file` | Yes | Audio upload |
| `session_id` | No | Reuse to continue an existing session |
| `language` | No | Language hint |
| `temperature` | No | Decoding temperature |

Event types: `transcription.chunk` (per completed chunk), `transcription.completed` (once, at the end).

```bash
curl --noproxy '*' \
  -F file=@question_store_hours.wav \
  http://127.0.0.1:8010/v1/audio/transcriptions/stream
```

---

## `WS /v1/realtime`

See [realtime-streaming-guide.md](./realtime-streaming-guide.md) for the
full protocol, VAD tuning, and a runnable client. Summary:

- Connect: `ws://<host>:8010/v1/realtime?intent=transcription[&session_id=...&language=...]`
- `session_id` is validated the same way as the HTTP endpoints — letters,
  digits, `-`, and `_` only, max 128 characters. An invalid value (e.g.
  containing `/` or `..`) is rejected with an `error` event and the socket
  is closed (code `1008`) rather than being used to build a storage path.
- Audio must be **PCM16** (signed 16-bit little-endian), mono, base64-encoded,
  pushed via `input_audio_buffer.append`. Default sample rate 16000 Hz,
  changeable via `session.update`. No server-side resampling.
- Limits: 5 MB per `append` message; any single utterance force-committed at
  120 seconds.

---

## Sessions

A session is identified by `session_id` and corresponds to
`storage/<session_id>/` on the service. The same validation (letters,
digits, `-`, `_` only; max 128 characters) applies everywhere a client can
supply `session_id` — HTTP form/query fields and the realtime WebSocket
query parameter alike — so a client-supplied value can never resolve
outside `storage/`. Reusing the same id across multiple uploads (or across
the lifetime of one realtime socket) appends transcript state and, when
sentiment is enabled, updates the session-level sentiment summary.
