# API Reference

Base URL: `http://127.0.0.1:8011` (default).

All endpoints return JSON unless noted. The speech endpoint also sets the
`X-Session-ID` response header on `wav` responses; clients that want to
correlate uploads with persisted storage should read it.

## `GET /health`

Liveness probe.

Response:

```json
{ "status": "ok" }
```

## `GET /v1/audio/voices`

Returns the configured model metadata, supported speakers, and the
currently supported language list.

Example:

```bash
curl --noproxy '*' http://127.0.0.1:8011/v1/audio/voices
```

## `POST /v1/audio/speech`

Synthesize speech from text.

JSON body fields:

| Field             | Required | Description                                                                         |
| ----------------- | -------- | ----------------------------------------------------------------------------------- |
| `model`           | Yes      | Required for OpenAI API compatibility; the configured service model is always used. |
| `input`           | Yes      | Text to synthesize.                                                                 |
| `voice`           | No       | Speaker name; defaults to the configured speaker.                                   |
| `language`        | No       | Only `English` is currently accepted.                                               |
| `instructions`    | No       | Optional speaking style guidance (where supported by the model).                    |
| `response_format` | No       | `wav` (raw `audio/wav`) or `json` (metadata + base64-encoded WAV).                  |

The optional `device` field accepts `CPU`, `GPU`, or `NPU` and defaults to the
service configuration. The service validates it against the configured runtime,
model, and devices visible inside its container. Unsupported or unavailable
selections are rejected without falling back to CPU.

Example — SpeechT5 (set `models.tts.name` to `microsoft/speecht5_tts` in
`config.yaml`):

```bash
status=$(
  curl --noproxy '*' -sS \
    -o speech.wav \
    -w '%{http_code}' \
    -X POST http://127.0.0.1:8011/v1/audio/speech \
    -H 'Content-Type: application/json' \
    -d '{
      "model": "default",
      "input": "The kiosk is ready for your next request.",
      "response_format": "wav"
    }'
)
if [ "$status" = "200" ]; then echo "Success: saved audio to speech.wav"; else echo "Failure: HTTP $status"; cat speech.wav; rm -f speech.wav; fi
```

> [!NOTE]
> SpeechT5 supports seven bundled voices — `Ryan`, `Miles`, `Aaron`,
> `Nora`, `Elena`, `Kabir`, `Angus` (the CMU Arctic ids `bdl`, `jmk`, `rms`,
> `clb`, `slt`, `ksp`, `awb` are accepted as aliases). Omitting `voice` uses
> `models.tts.default_speaker`. Only English is supported, and `instructions`
> are rejected. Call `GET /v1/audio/voices` for the list with descriptions.

Example — Qwen TTS (set `models.tts.name` to a Qwen model in `config.yaml`):

```bash
status=$(
  curl --noproxy '*' -sS \
    -o speech.wav \
    -w '%{http_code}' \
    -X POST http://127.0.0.1:8011/v1/audio/speech \
    -H 'Content-Type: application/json' \
    -d '{
      "model": "default",
      "input": "The kiosk is ready for your next request.",
      "voice": "Ryan",
      "language": "English",
      "instructions": "Speak clearly and warmly.",
      "response_format": "wav"
    }'
)
if [ "$status" = "200" ]; then echo "Success: saved audio to speech.wav"; else echo "Failure: HTTP $status"; cat speech.wav; rm -f speech.wav; fi
```

## `GET /metrics`

Prometheus text exposition (`Content-Type: text/plain; version=...`) of
synthesis and operational measurements. Existing speech responses and
`GET /v1/performance` are unchanged.

The service exposes these metrics directly. A Prometheus or Telegraf
collector can scrape them, but startup and synthesis require no Metrics
Manager, collector configuration, or connection to a collector. If an older image
does not expose `/metrics`, treat the metrics as unavailable, not as a
synthesis failure.

```bash
curl --noproxy '*' -fsS http://127.0.0.1:8011/metrics
```

Use the port mapped by your deployment if it differs from the default.
Send a successful speech request before checking for timing samples.

### Synthesis request KPIs

| Series | Type | Meaning |
| --- | --- | --- |
| `tts_time_to_first_audio_seconds` | histogram | Request start to the first playable audio encoded and ready to send (WAV, plus base64/JSON where used). For `/v1/audio/speech` and single-chunk backends (SpeechT5) it equals `tts_generate_seconds`. Not playback start. |
| `tts_generate_seconds` | histogram | Request start to the final encoded audio. |
| `tts_rtf` | histogram | Real-time factor: `tts_generate_seconds` divided by the audio duration computed from the raw samples. Skipped when the audio is empty. |
| `tts_queue_wait_seconds` | histogram | Time waiting for the backend inference lock (summed over phrases on the stream). Absent for backends without a lock. |
| `tts_requests_total{outcome}` | counter | Requests by outcome: `ok`, `error`, `timeout`. `timeout` is exported at 0; the service has no request timeouts. |
| `tts_requests_in_flight` | gauge | Requests currently being synthesized. |

Labels: `model` (`models.tts.name`), `device` (resolved inference device,
`unknown` if the request failed before resolution), `precision`
(`models.tts.dtype` for models that use it, `default` for Kokoro's fixed
ONNX weights), and `outcome` on the counter. No request content, IDs, or
session IDs are used as labels.

The same metrics cover Kokoro (ONNX Runtime on CPU, regardless of the
configured runtime) and SpeechT5 (OpenVINO GenAI on CPU or GPU).
Availability of other model/runtime combinations is documented in
[configuration](get-started/configuration.md).

Counting rules:

- Each request is counted once. Caller-input rejections (HTTP 400 and 422,
  and the same rejections reported as an SSE error event before any audio,
  including input with no pronounceable characters) are not counted. A
  backend failure that the service also answers with HTTP 400 (for example
  a model checkpoint that does not match the configured variant) counts as
  `error`.
- HTTP 5xx responses, audio encoding failures, and streams that fail after
  HTTP 200 (SSE error event) count as `error`. They add no generate, RTF or
  queue-wait samples; a stream that already sent audio keeps its time to
  first audio sample.
- Timers start when the endpoint handler runs, so request body parsing and
  any wait for a server worker thread are excluded. On the stream, generate
  time stops when the final audio event is encoded, before sending that
  event or completing the backend iterator. It includes the time spent
  sending earlier chunks to a slow client.
- A client that disconnects from the stream is counted neither `ok` nor
  `error`; time to first audio is still recorded if the first chunk was encoded.
  In-flight cleanup is deterministic on disconnect, including when sending
  an SSE error event fails; an already-recorded service error remains an error.
  Success is counted when the final `[DONE]` event has been sent, even if
  the client disconnects right after it.
- Startup warm-up is not counted.
- Latency buckets reach 300 s (a cold iGPU can take 40-75 s per new input
  shape); RTF buckets cover 0.025-100.

### Mode-specific synthesis KPIs

| Series | Type | Measurement and population |
| --- | --- | --- |
| `tts_synthesis_request_duration_seconds` | histogram | Handler entry to terminal outcome (`ok`, `rejected`, `error`, or `cancelled`), in seconds; use `_count` for request totals. A buffered success ends at response construction, not network delivery. An SSE success ends after sending `[DONE]`; an error/rejection ends when detected. A disconnect ends after in-progress synthesis and generator cleanup. |
| `tts_synthesis_encoding_seconds` | histogram | One attempt (`ok` or `error`) per buffered response or SSE audio event. Includes WAV creation and any base64/JSON or SSE framing, but not network sending or disk persistence. |
| `tts_native_synthesis_seconds` | histogram | One attempt (`ok` or `error`) per actual synthesis call inside an adapter, timed from call to return or exception. Excludes lock wait, adapter work outside the call, persistence, and response encoding. |
| `tts_native_synthesis_rtf` | histogram | Successful native call seconds divided by the duration of its nonempty audio, computed from raw samples. Less than 1 is faster than real time. Not a replacement for `tts_rtf`. |

`mode` is `wav` or `json` on `/v1/audio/speech` and `sse` on
`/v1/audio/speech/stream`. Schema rejections (HTTP 422) never reach the
handler and are not observed. Timing excludes parsing and waiting to enter
the handler. A failed or cancelled
request does not erase native work that already ran. An error already
detected by the service remains an error even if the client disconnects.

The native series also carry `model`, `runtime`, `device` and `precision`.
Kokoro reports `onnxruntime`, `CPU`, and `default` under all runtime selectors:
one native call for a buffered response, or one per synthesized SSE phrase.
SpeechT5 reports `openvino`, the resolved device, and configured export
precision (for example `fp16`), with one call and one audio chunk on either
path. Native time is adapter-call wall time, not accelerator kernel time.
Qwen3-TTS and Parler-TTS adapter metrics are not validated on the stock image. It
lacks `qwen-tts` (its Transformers pin conflicts with the service requirement)
and `parler-tts`. On a PyTorch GPU, Parler's final device-to-host copy is
outside the measured call. Startup warm-up
does not contribute to any synthesis KPI.

No metric uses client text, voice, session IDs, or URLs as labels.

### Multiprocess scraping

Multiple workers: with `TEXT_TO_SPEECH_WORKERS` greater than 1, set
`PROMETHEUS_MULTIPROC_DIR` to an empty directory writable by the service user
(for example a `tmpfs` mount) so `/metrics` aggregates all workers; the
in-flight gauges sum live workers (`livesum`; gauge files of exited workers
are dropped at scrape time, but their counters and histograms remain).
Set the variable before Python starts.
Use a directory dedicated to this service instance, shared only by workers
in the same PID namespace. Empty it on every service start (a fresh `tmpfs`
does this). Without the variable, each worker reports only its own requests
and a warning is logged at startup. An unusable configured directory or a
failed scrape returns HTTP 503 on `/metrics` without blocking the service.
Restore or replace storage and restart the service to recover from an invalid
startup configuration. Do not truncate files in a running worker's directory.

## Sessions

When `pipeline.persist_outputs` is enabled, each `wav` response is
associated with a `session_id` returned in the `X-Session-ID` header. The
corresponding WAV and metadata are written under
`storage/<session_id>/`.

## Supporting Resources

- Startup and deployment guides:
  - [Get Started](./get-started.md)
  - [Run with Docker](./get-started/run-container.md)
  - [Run on the Host](./how-to-guides/run-standalone.md)
- Configuration of ASR and sentiment backends:
  - [Configuration Guide](./get-started/configuration.md)
