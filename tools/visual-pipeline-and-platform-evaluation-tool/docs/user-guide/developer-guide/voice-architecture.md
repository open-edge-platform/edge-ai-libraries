<!-- SPDX-FileCopyrightText: (C) 2026 Intel Corporation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Audio Pipeline Architecture: STT, TTS and Metrics

These diagrams describe the implemented Audio integration as of 2026-12-09.
They follow the [C4 model](https://c4model.com/diagrams) at System Context,
Container and Component levels only. Flow diagrams describe runtime behavior;
there is no Code-level diagram.

## Scope and Notation

- The system of interest is ViPPET. Browser operators and headless automation
  use its public API. Audio Analyzer, Text to Speech, Model
  Download and Metrics Manager are independently deployable supporting software
  systems, even when installed in the same Docker Compose stack.
- A C4 container is an application or data store, not necessarily a Docker
  container. The browser SPA and its Nginx web server are separate C4 containers;
  Nginx serves the SPA from the `vippet-ui` Docker image.
- Each Component view zooms into one ViPPET container. Components describe
  existing responsibilities, not proposed services or new source files.
- Relationships in C4 diagrams describe dependencies/calls; response data is
  summarized in their labels. Flow diagrams show response direction explicitly.
- C4 notation is rendered using Mermaid `flowchart`: every box identifies its
  type, technology where relevant, and responsibility. Blue boxes belong to
  ViPPET; gray boxes are dependencies outside the view's system/container boundary.
  Runtime diagrams use `sequenceDiagram` and `flowchart`. This avoids the
  overlapping labels of Mermaid's experimental native C4 layout.
- Unrelated video pipelines, LLMs, chat history and kiosk-core are out of scope.
  STT and TTS are independent conversions, not an automatic chained conversation.

## C4 Level 1: System Context

```mermaid
flowchart TB
  operator["Operator<br/>[Person]<br/>Runs Audio pipelines in the browser"]:::person
  automation["Automation client<br/>[External software system]<br/>Runs Audio pipelines headlessly"]:::external
  vippet["ViPPET<br/>[Software system]<br/>Audio catalog, jobs and metrics"]:::internal
  asr["Audio Analyzer<br/>[External software system]<br/>Transcribes recordings"]:::external
  tts["Text to Speech<br/>[External software system]<br/>Synthesizes speech"]:::external
  models["Model Download<br/>[External software system]<br/>Downloads catalog checkpoints"]:::external
  samples["Open Speech Repository<br/>[External software system]<br/>Hosts allowlisted WAV samples"]:::external
  telemetry["Metrics Manager<br/>[External software system]<br/>Collects platform telemetry"]:::external
  hub["Hugging Face Hub<br/>[External software system]<br/>Hosts Whisper Base and SpeechT5"]:::external
  operator -->|Uses web UI| vippet
  automation -->|Uses public Audio HTTP API| vippet
  vippet -->|Recording to transcript| asr
  vippet -->|Text to audio| tts
  vippet -->|Requests catalog model installation| models
  vippet -->|Downloads an operator-selected sample| samples
  vippet -->|Subscribes to platform metrics| telemetry
  asr -->|Downloads its own model on first start| hub
  tts -->|Downloads its own model on first start| hub
  models -->|Downloads PyTorch checkpoints| hub
  classDef person fill:#08427b,color:#fff,stroke:#052e56
  classDef internal fill:#1168bd,color:#fff,stroke:#0b4884
  classDef external fill:#666,color:#fff,stroke:#444
```

The operator uses the ViPPET UI, while automation uses the same ViPPET Audio API
without a browser. Direct upstream API access is possible through published
service ports, but bypasses the ViPPET proxy and its controls. Audio Analyzer
and Text to Speech provision their own models; the Model Download path only
fills the ViPPET catalog (see [Flow: Voice Model Provisioning](#flow-voice-model-provisioning)).

## C4 Level 2: Containers

```mermaid
flowchart TB
  operator["Operator<br/>[Person]"]:::person
  automation["Automation client<br/>[External software system]"]:::external
  subgraph vippet[ViPPET - System]
    direction TB
    spa["Browser UI<br/>[Container: React / TypeScript]<br/>Audio catalog, execution, Jobs, notifications, model installation and metrics"]:::internal
    web["UI web server<br/>[Container: Nginx :80]<br/>Serves assets and proxies API / SSE"]:::internal
    api["Backend<br/>[Container: FastAPI / Python :7860]<br/>Catalog, process-local jobs and artifacts"]:::internal
    spa -->|"Assets, API requests and SSE<br/>HTTP; HTTPS at deployment edge"| web
    web -->|"/api/v1/voice/*, /api/v1/jobs/audio/* and model APIs<br/>HTTP :7860"| api
  end
  asr["Audio Analyzer<br/>[External software system]<br/>Whisper Base / OpenVINO"]:::external
  tts["Text to Speech<br/>[External software system]<br/>SpeechT5 / OpenVINO"]:::external
  asrmodels[("voice_asr_models<br/>[External data store: named volume]<br/>Audio Analyzer OpenVINO models")]:::external
  ttsmodels[("voice_tts_models<br/>[External data store: named volume]<br/>Text to Speech OpenVINO models")]:::external
  hub["Hugging Face Hub<br/>[External software system]<br/>Model source"]:::external
  samples["Open Speech Repository<br/>[External software system]<br/>Allowlisted WAV source"]:::external
  downloader["Model Download<br/>[External software system :8000]<br/>Catalog download jobs"]:::external
  modelstore[("Shared model storage<br/>[External data store]<br/>shared/models/output")]:::external
  audiostore[("Managed Audio storage<br/>[External data store]<br/>shared/audio input and output")]:::external
  telemetry["Metrics Manager<br/>[External software system]<br/>SSE, Telegraf and hardware collectors"]:::external
  operator -->|Browser interaction| spa
  automation -->|"Catalog and managed jobs<br/>HTTP JSON / multipart"| web
  api -->|"POST /v1/audio/transcriptions<br/>HTTP multipart :8010; JSON response"| asr
  api -->|"POST /v1/audio/speech<br/>HTTP JSON :8011; WAV response"| tts
  api -->|"Start and poll catalog model jobs<br/>HTTP JSON :8000"| downloader
  api -->|"Checks catalog checkpoint exists<br/>(sets Installed)"| modelstore
  api -->|"Downloads allowlisted WAV; 30-second deadline, 2 MiB limit"| samples
  api -->|"Installs samples; reads STT input; publishes TTS WAV; prunes orphaned output at startup"| audiostore
  downloader -->|"Downloads PyTorch checkpoints"| hub
  downloader -->|"Writes PyTorch checkpoints<br/>(not read by Voice services)"| modelstore
  asr -->|"Downloads Whisper Base on first start"| hub
  asr -->|"Exports, stores and loads OpenVINO model"| asrmodels
  tts -->|"Downloads SpeechT5 on first start"| hub
  tts -->|"Exports, stores and loads OpenVINO model"| ttsmodels
  web -->|"GET /metrics/stream<br/>HTTP / SSE :9090"| telemetry
  classDef person fill:#08427b,color:#fff,stroke:#052e56
  classDef internal fill:#1168bd,color:#fff,stroke:#0b4884
  classDef external fill:#666,color:#fff,stroke:#444
```

Nginx streams Voice request bodies and disables response caching. The backend
stages each upload to a private temporary file, and the background job then
streams that file to Audio Analyzer, which owns input validation. Upload limits
are described in [Flow: Managed Speech to Text](#flow-managed-speech-to-text).
The backend retains response-size and deadline limits. Upstream failures end the
job as `FAILED` with a sanitized message and stable failure category. Arbitrary
upstream bodies are not exposed or logged.
Environment HTTP proxy settings are not used for these calls.
Sample downloads use a separate, proxy-aware HTTP client; they are not Audio jobs
and do not consume STT/TTS admission slots.

### Deployment and Storage Boundaries

- The current Compose file publishes `8010:8010` and `8011:8011` without a
  loopback host address. Network reachability depends on the host/firewall;
  these bindings are not restricted to localhost by this configuration.
  Protect direct access with deployment-level access control and TLS.
- Audio Analyzer and Text to Speech provision their own models. On first
  start, each downloads its configured model from Hugging Face, exports it to
  OpenVINO (Whisper Base with `int8` weights, SpeechT5 with `fp16`) and stores
  it in its own named volume, `voice_asr_models` or `voice_tts_models`. Later
  starts reuse the volume. Each service compiles the model for the configured
  or per-request device when it loads it. Neither service mounts
  `shared/models`. A first start needs Hugging Face access from the service
  container; until provisioning completes, the service is not healthy (the
  Compose health checks allow a 15-minute start period).
- The Models page starts ViPPET background jobs for the `voice-whisper-base`
  and `voice-speecht5` catalog entries. `ModelManager` forwards their Hugging
  Face requests to Model Download with `download_path="."`, polls the returned
  job, and marks a model Installed when its PyTorch checkpoint exists under
  `shared/models/output/huggingface`. The Audio pipeline `required_models`
  gate uses this state. The Voice services never read these checkpoints; see
  [Known limitations](../user-guide/voice-conversion.md#known-limitations).
- ASR keeps runtime cache, chunks and storage in `voice_asr_cache`,
  `voice_asr_chunks` and `voice_asr_storage`. Recordings/transcripts can persist
  in its storage volume; clear-on-startup is enabled, not a per-request retention
  guarantee. Exit-time chunk cleanup is disabled because the chunks path is a
  volume mount; failed or interrupted runs can therefore leave chunks behind.
  TTS keeps runtime cache and storage in `voice_tts_cache` and
  `voice_tts_storage`, but `PERSIST_OUTPUTS=false` disables output persistence.
- ViPPET stores the registered STT recordings and every completed managed TTS
  job artifact in the mounted `shared/audio` tree. TTS runs use UUID-named files
  under `shared/audio/output`. Audio job metadata
  and STT transcripts are process-local. Uploaded or recorded managed STT input
  is copied to a UUID-named file in a private manager-owned temporary directory
  and removed after success, failure, cancellation, registration failure, or
  shutdown. `make clean` removes generated TTS artifacts and the whole
  `shared/audio/input` tree, but not named volumes; see the
  [user guide](../user-guide/voice-conversion.md#deployment) for everything it
  removes. Browser results and per-conversion timings remain
  in React state; blob URLs are revoked during cleanup.
- Clients use the ViPPET API through Nginx. Run requests return `202`, then
  clients poll process-local job state.
- Hardware overrides determine the default service devices and which device
  nodes are mounted. Each Audio variant selects among compatible,
  visible devices. Telemetry reflects the whole host and can include unrelated
  workloads on those devices.

## C4 Level 3: Browser UI Components

```mermaid
flowchart TB
  web["UI web server<br/>[Container: Nginx]<br/>Voice API and SSE proxy"]:::external
  subgraph spa[Browser UI - Container]
    direction TB
    catalog["PipelineCards<br/>[Component: React]<br/>Shared cards in the Audio tab of Pipelines"]:::internal
    voice["VoiceConversion<br/>[Component: React]<br/>Route-selected STT or TTS workflow"]:::internal
    variant["PipelineVariantSelect<br/>[Component: React]<br/>Route-backed Audio device variant selection"]:::internal
    recorder["Recording adapter<br/>[Component: Web Audio]<br/>captureWav prepares local PCM WAV"]:::internal
    audio["VoiceAudio<br/>[Component: Web Audio / Recharts]<br/>Waveform and native audio playback"]:::internal
    timings["VoiceMetrics<br/>[Component: React]<br/>Request and service round-trip timings"]:::internal
    jobs["Jobs / Audio tab<br/>[Component: React / RTK Query]<br/>Oldest-first Audio job list polled every 2 seconds"]:::internal
    detail["AudioJobDetail<br/>[Component: React / RTK Query]<br/>Polls status and displays transcript or WAV link"]:::internal
    notifications["Toaster / shared toast<br/>[Component: Sonner]<br/>Audio run lifecycle notifications"]:::internal
    stream["MetricsProvider / useMetricsStream<br/>[Component: EventSource]<br/>Shared SSE subscription and reconnect"]:::internal
    store["Metrics state<br/>[Component: Redux Toolkit]<br/>Current samples and connection state"]:::internal
    dashboard["MetricsDashboard<br/>[Component: React / Recharts]<br/>useMetrics and useMetricHistory"]:::internal
    cards["MetricCard<br/>[Component: React]<br/>Shared numeric presentation"]:::internal
    voice -->|"Uploaded or recorded STT<br/>Async capture and AbortSignal"| recorder
    voice -->|Renders selected route variant| variant
    variant -->|Updates route parameters| voice
    voice -->|Blob URL props| audio
    voice -->|Timing props| timings
    voice -->|Lifecycle events| notifications
    voice -->|Always mounts below VoiceMetrics in right rail; no video metrics| dashboard
    jobs -->|Opens selected Audio job| detail
    stream -->|Dispatches Redux actions| store
    dashboard -->|Reads Redux selectors| store
    dashboard -->|Renders platform values| cards
  end
  catalog -->|"GET /api/v1/voice/pipelines"| web
  catalog -->|"Opens first variant"| voice
  voice -->|"All STT: start and poll managed job; JSON recording or multipart file"| web
  voice -->|"All TTS: start job with input/voice, poll and fetch artifact"| web
  jobs -->|"GET /api/v1/jobs/audio/status"| web
  detail -->|"GET /api/v1/jobs/audio/{job_id}/status until terminal"| web
  stream -->|"SSE subscription"| web
  classDef internal fill:#1168bd,color:#fff,stroke:#0b4884
  classDef external fill:#666,color:#fff,stroke:#444
```

The route selects one STT or TTS pipeline view; there are no operation tabs.
STT sends a selected predefined recording as JSON, or an uploaded or recorded
file as multipart, to the managed run endpoint. Every UI STT and TTS
conversion uses a managed job polled through
`GET /api/v1/jobs/audio/{job_id}/status`; TTS retrieves its persisted artifact
after completion.

The Audio tab on the shared Jobs page polls oldest-first operational summaries.
Its detail view polls until `COMPLETED`, `FAILED`, or `CANCELLED`, then displays
the transcript or managed WAV link when available. `VoiceConversion` publishes
lifecycle notifications through the application-level Sonner toaster. These
notifications complement, rather than replace, inline errors and result panels.

`VoiceMetrics` does not read global service `/v1/performance` values. On desktop,
it and the always-visible platform `MetricsDashboard` share the right-hand rail;
on smaller viewports, that rail stacks below the active Voice workflow.
`MetricsProvider` is mounted at application level, so the dashboard does not
create another SSE subscription. The dashboard's local history is created on
mount and discarded on unmount; its hook keeps a 60-second window with updates
no more often than once per second.

## C4 Level 3: Backend Components

```mermaid
flowchart TB
  web["UI web server<br/>[Container: Nginx]<br/>Forwards Voice HTTP requests"]:::external
  automation["Automation client<br/>[External software system]<br/>Uses the public ViPPET API"]:::external
  subgraph api[Backend - Container]
    direction TB
    voiceroutes["Voice pipeline routes<br/>[Component: FastAPI / Pydantic]<br/>Catalog, recordings, 202 starts and artifact response"]:::internal
    jobsroutes["Audio Jobs routes<br/>[Component: FastAPI / Pydantic]<br/>List, status and stop for Audio jobs"]:::internal
    available["require_voice_available<br/>[Component: FastAPI dependency]<br/>Rejects Voice and Audio job routes with 503 after failed startup"]:::internal
    startup["Voice initialization<br/>[Component: FastAPI lifespan / Python]<br/>Validates job limit, prunes outputs and initializes singletons"]:::internal
    adapter["audio_service_client<br/>[Component: httpx / asyncio / perf_counter]<br/>Speech calls, sample downloads, bounded reads, deadlines and sanitized errors"]:::internal
    assets["AudioAssetsManager<br/>[Component: Python / wave]<br/>Allowlisted samples, atomic installation and startup output pruning"]:::internal
    audiocatalog["AudioPipelineManager<br/>[Component: Python / YAML]<br/>Strict preset definitions"]:::internal
    audiojobs["AudioPipelineJobManager<br/>[Component: asyncio singleton]<br/>Admission slots, private STT staging, job state, retention and atomic TTS artifacts"]:::internal
    modelapi["Model routes / ModelManager<br/>[Component: FastAPI / Python]<br/>Catalog, background jobs and installed state"]:::internal
    catalog["Voice model catalog<br/>[Component: DB-backed models / model_variants]<br/>Seeded from vippet/models/*.yaml; requests, variants and install state"]:::internal
    voiceroutes -->|Availability dependency| available
    jobsroutes -->|Availability dependency| available
    startup -->|Prune orphaned output before enabling Voice| assets
    startup -->|Initialize catalog| audiocatalog
    startup -->|Initialize job manager| audiojobs
    voiceroutes -->|"Reserve before body parsing; start job; read artifact metadata"| audiojobs
    jobsroutes -->|"AudioPipelineJobManager(): snapshots and cancellation"| audiojobs
    audiojobs -->|Execute STT or TTS and measure service round trip| adapter
    voiceroutes -->|List recordings and download a sample| assets
    assets -->|Fetch allowlisted URL with size and WAV checks| adapter
    voiceroutes -->|Lists pipeline definitions| audiocatalog
    audiojobs -->|Resolves pipeline and variant| audiocatalog
    audiojobs -->|Resolve registered STT path and TTS output directory| assets
    modelapi -->|Reads download requests and required variants| catalog
    modelapi -->|Persists variant and aggregate install state| catalog
  end
  asr["Audio Analyzer<br/>[External software system]<br/>Transcription service :8010"]:::external
  tts["Text to Speech<br/>[External software system]<br/>Synthesis service :8011"]:::external
  samples["Open Speech Repository<br/>[External software system]<br/>Allowlisted WAV source"]:::external
  downloader["Model Download<br/>[External software system]<br/>Hugging Face plugin :8000"]:::external
  modelstore[("Shared model storage<br/>[External data store]<br/>shared/models/output PyTorch checkpoints")]:::external
  asrmodels[("voice_asr_models<br/>[External data store: named volume]<br/>Audio Analyzer OpenVINO models")]:::external
  ttsmodels[("voice_tts_models<br/>[External data store: named volume]<br/>Text to Speech OpenVINO models")]:::external
  audiostore[("Managed Audio storage<br/>[External data store]<br/>Registered STT input and UUID TTS output")]:::external
  web -->|"Catalog, managed starts and artifact"| voiceroutes
  web -->|"/api/v1/jobs/audio/*"| jobsroutes
  automation -->|"Managed jobs"| web
  web -->|"Model list, install and job status<br/>HTTP JSON"| modelapi
  adapter -->|"POST /v1/audio/transcriptions<br/>HTTP multipart; JSON response"| asr
  adapter -->|"POST /v1/audio/speech<br/>HTTP JSON; WAV response"| tts
  adapter -->|"GET allowlisted sample URL<br/>Proxy-aware HTTP client; redirects disabled"| samples
  assets -->|"Install samples atomically; inspect recordings; prune orphaned output"| audiostore
  audiojobs -->|"Read registered STT WAV; atomically publish and evict TTS artifacts"| audiostore
  voiceroutes -->|"Completed TTS FileResponse"| audiostore
  modelapi -->|"POST downloads with download_path=#quot;.#quot;; poll jobs"| downloader
  modelapi -->|"Checks catalog checkpoint exists<br/>(sets Installed)"| modelstore
  downloader -->|"Writes PyTorch checkpoints<br/>(not read by Voice services)"| modelstore
  asr -->|"Provisions on first start and loads own model"| asrmodels
  tts -->|"Provisions on first start and loads own model"| ttsmodels
  classDef internal fill:#1168bd,color:#fff,stroke:#0b4884
  classDef external fill:#666,color:#fff,stroke:#444
```

The Voice router validates requests, the job manager owns background execution,
and `audio_service_client.py` handles upstream communication. The Jobs router lists,
reads and stops jobs through the same `AudioPipelineJobManager()` singleton;
neither router imports the other or passes manager instances between layers.
`AudioPipelineJobManager` and `AudioPipelineManager` use thread locks for
singleton construction and initialization. Voice startup initializes them before
enabling the API, and shutdown stops the job manager only when Voice initialized
successfully. `AudioAssetsManager()` provides the shared input and output storage.
All three managers synchronize construction and initialization; failed initialization
is not marked complete. The availability dependency checks startup state only; it
does not construct or inject managers.

Sample downloads are separate from conversion jobs. The Voice route delegates to
`AudioAssetsManager.download_sample_recording`, which selects an allowlisted URL
and reuses an existing valid sample. The HTTP client applies a 30-second download
deadline and a 2 MiB response limit, disables redirects, and validates the media
type and WAV structure. The manager then installs the file atomically. The route
maps domain errors to `404`, `500`, `502`, or `504`; downloads return `200`, not a job ID.

The job manager guards its job and task maps with an `asyncio.Lock`. It returns
list snapshots oldest first by creation time and retains every active job plus
at most 500 terminal jobs. Evicting an older terminal TTS job removes its
managed artifact. Uploaded audio is first copied to a UUID-named file in a
manager-owned temporary directory, opened for conversion, and deleted during
cleanup on every terminal path. Predefined-recording STT opens the
registered WAV; TTS atomically publishes a UUID-named artifact.
Jobs expose service timing in `service_round_trip_ms`.
Admission reservations are acquired before parsing request bodies and transferred
to execution tasks. `AUDIO_MAX_CONCURRENT_JOBS` (default `2`) bounds combined STT
and TTS uploads, staging, execution and cleanup; capacity exhaustion returns
`429` without queuing. Slots are released only after both request and execution
cleanup finish; an unaccepted request releases its slot after request cleanup.
A terminal job state can therefore be visible before its slot is released.
One backend process and exclusive output
ownership are required. Invalid limit configuration disables Voice.
Before enabling Voice at startup, orphaned UUID-named WAVs and manager temporary
files in output are pruned without recursion or following symlinks. Failure
disables Voice rather than silently skipping retention.
Model routes and `ModelManager` remain separate from the Voice router but run
in the same backend container.

## Flow: Voice Model Provisioning

Two independent paths provision Voice models. The catalog path decides whether
the UI enables Run; the service path provides the models that actually run.
Nothing orders or connects them.

```mermaid
sequenceDiagram
  autonumber
  actor Operator
  participant UI as Models page / browser
  participant API as ViPPET ModelManager
  participant Catalog as Models DB
  participant Download as Model Download
  participant Store as shared/models/output
  participant Hub as Hugging Face Hub
  participant Service as Audio Analyzer or Text to Speech
  participant Volume as voice_asr_models or voice_tts_models
  par Catalog install (gates Run)
    Operator->>UI: Install Whisper Base or SpeechT5
    UI->>API: POST /api/v1/models/download through Nginx
    API->>Catalog: Resolve download request and variants
    API-->>UI: 202 Accepted with ViPPET job ID
    API->>Download: POST /api/v1/models/download?download_path=.
    Download->>Hub: Download PyTorch checkpoint
    Download->>Store: Write huggingface/.../pytorch_model.bin
    loop Until the external job completes or fails
      API->>Download: GET /api/v1/jobs/{job_id}
      Download-->>API: Processing, completed or failed
      UI->>API: Poll ViPPET model job status through Nginx
      API-->>UI: Download progress
    end
    API->>Store: Check catalog checkpoint exists
    API->>Catalog: Persist variant and install state (Installed)
    Note over UI,Catalog: Audio pipeline Run is enabled when required_models are Installed
  and Service self-provisioning (used for inference)
    Service->>Volume: Look for a complete model
    alt First start or incomplete model
      Service->>Hub: Download Whisper Base or SpeechT5
      Service->>Service: Export to OpenVINO (int8 Whisper, fp16 SpeechT5)
      Service->>Volume: Store exported model
    end
    Service->>Volume: Load model
    Service->>Service: Compile for configured device and report healthy
  end
  Note over Store,Service: Voice services never read shared/models
```

The two paths share no state: starting the services before or after a catalog
install makes no difference to them, and a service that fails to provision its
model makes Audio jobs end as `FAILED` even when the catalog shows Installed.
Health and network requirements are listed in
[Deployment and Storage Boundaries](#deployment-and-storage-boundaries); the
resulting duplicate download is described in
[Known limitations](../user-guide/voice-conversion.md#known-limitations).

## Flow: Managed Speech to Text

```mermaid
sequenceDiagram
  autonumber
  actor Client as Browser UI or headless client
  participant Web as Nginx
  participant API as Audio pipeline routes
  participant Status as Audio Jobs routes
  participant Jobs as AudioPipelineJobManager
  participant Assets as AudioAssetsManager
  participant Adapter as audio_service_client
  participant ASR as Audio Analyzer
  Client->>Web: POST .../speech-to-text/variants/{variant}/runs
  Web->>API: Stream request (Nginx body limit 200 MiB)
  API->>Jobs: reserve_job before body parsing
  alt Manager closing
    Jobs-->>API: AudioJobsClosingError
    API-->>Web: 503 without parsing body or creating a job
    Web-->>Client: 503
  else Capacity exhausted
    Jobs-->>API: AudioJobCapacityError
    API-->>Web: 429 without parsing body or creating a job
    Web-->>Client: 429
  else Slot reserved
    Note over API,Jobs: Parse, validate and stage within the 120-second request deadline
    alt Predefined recording
      API->>API: Parse JSON recording and language
      API->>Jobs: start_job with recording and reservation
      Jobs->>Assets: Validate registered recording exists
      Assets-->>Jobs: Validated local path
    else Uploaded or recorded input
      API->>API: Parse multipart file and language
      API->>Jobs: start_job with upload and reservation
      Jobs->>Jobs: Copy to private temporary file (file limit 200 MiB)
    end
    Note over API,Jobs: Validation or staging errors return HTTP errors and clean up without accepting a job
    break Shutdown begins after admission, before job registration
      Jobs->>Jobs: Reject registration and delete staged input if present
      Jobs-->>API: AudioJobsClosingError
      API->>Jobs: Finish request cleanup and release reservation
      API-->>Web: 503 without creating a job
      Web-->>Client: 503
    end
    Jobs->>Jobs: Register RUNNING job and schedule execution
    Jobs-->>API: RUNNING snapshot with UUID
    API-->>Web: 202 Accepted with job_id
    Web-->>Client: Forward start response
    API->>Jobs: Mark request cleanup finished
    par Background conversion
      Jobs->>Jobs: Open registered WAV or staged upload
      Jobs->>Adapter: execute_transcription with metadata, language and device
      Adapter->>ASR: POST /v1/audio/transcriptions with original audio stream
      alt Success
        ASR-->>Adapter: Transcription JSON
        Adapter-->>Jobs: Validated transcript and service round trip
        Jobs->>Jobs: Store result and set COMPLETED
      else Upstream failure
        Adapter-->>Jobs: Typed, sanitized SpeechServiceError
        Jobs->>Jobs: Log category and set FAILED with error and error_code
      end
      Jobs->>Jobs: Delete staged input and finish execution cleanup
      Jobs->>Jobs: Release slot once request cleanup has also finished
    and Status polling
      loop Until COMPLETED, FAILED or CANCELLED
        Client->>Web: GET /api/v1/jobs/audio/{job_id}/status
        Web->>Status: Forward status request
        Status->>Jobs: Read process-local snapshot
        Jobs-->>Status: State, result, timing and sanitized error fields
        Status-->>Web: Job JSON
        Web-->>Client: Job JSON
      end
    end
  end
```

Managed STT accepts either a JSON body with a registered `recording` and a
two-letter `language`, or multipart `file` and `language` fields for uploaded
and recorded audio. The route stages multipart input before returning `202`; the
job owns and deletes that temporary input on every terminal path and shutdown.
Uploads are limited to 200 MiB in both places: Nginx applies
`client_max_body_size 200m` to the whole multipart request and usually rejects
an oversized upload first with its own HTML `413`; the backend applies
`MAX_STT_UPLOAD_BYTES` to the file content while staging and returns a JSON
`413`. Upstream errors are recorded on the accepted background job rather than
returned as start-request errors. The client sees a `FAILED` job with a sanitized
`error` and `error_code`.
The completed transcript and job metadata are process-local and disappear when
the backend restarts; no STT artifact is created.
The execution branch assumes successful validation and staging. Background
execution can overlap delivery of the `202` response. Cancellation is described in
[Flow: Errors and Cancellation](#flow-errors-and-cancellation).

## Flow: Managed Text to Speech

```mermaid
sequenceDiagram
  autonumber
  actor Client as Browser UI or headless client
  participant Web as Nginx
  participant API as Audio pipeline routes
  participant Status as Audio Jobs routes
  participant Jobs as AudioPipelineJobManager
  participant Adapter as audio_service_client
  participant TTS as Text to Speech
  participant Store as shared/audio/output
  Client->>Web: POST .../text-to-speech/variants/{variant}/runs with input and voice
  Web->>API: Forward request
  API->>Jobs: reserve_job before body parsing
  alt Manager closing
    Jobs-->>API: AudioJobsClosingError
    API-->>Web: 503 without parsing body or creating a job
    Web-->>Client: 503
  else Capacity exhausted
    Jobs-->>API: AudioJobCapacityError
    API-->>Web: 429 without parsing body or creating a job
    Web-->>Client: 429
  else Slot reserved
    API->>API: Parse JSON and validate 1-200 characters and supported voice
    API->>Jobs: start_job with input, voice and reservation
    Jobs->>Jobs: Validate pipeline and variant
    break Shutdown begins after admission, before job registration
      Jobs-->>API: AudioJobsClosingError
      API->>Jobs: Finish request cleanup and release reservation
      API-->>Web: 503 without creating a job
      Web-->>Client: 503
    end
    Jobs->>Jobs: Register RUNNING job and schedule task
    Jobs-->>API: RUNNING snapshot with UUID
    API-->>Web: 202 Accepted with job_id
    Web-->>Client: Forward start response
    API->>Jobs: Mark request cleanup finished
    par Background conversion
      Jobs->>Adapter: execute_synthesis with text, voice and device
      Adapter->>TTS: POST /v1/audio/speech
      alt Success
        TTS-->>Adapter: WAV body
        Adapter-->>Jobs: Header-checked WAV and service round trip
        Jobs->>Store: Write temporary file and atomically publish {job_id}.wav
        Jobs->>Jobs: Store artifact path and timing, set COMPLETED
      else Upstream failure
        Adapter-->>Jobs: Typed, sanitized SpeechServiceError
        Jobs->>Jobs: Log category and set FAILED with error and error_code
      end
      Jobs->>Jobs: Finish execution cleanup
      Jobs->>Jobs: Release slot once request cleanup has also finished
    and Status polling
      loop Until COMPLETED, FAILED or CANCELLED
        Client->>Web: GET /api/v1/jobs/audio/{job_id}/status
        Web->>Status: Forward status request
        Status->>Jobs: Read process-local snapshot
        Jobs-->>Status: Job snapshot
        Status-->>Web: Job JSON with artifact_url only when available
        Web-->>Client: Job JSON
      end
    end
    opt COMPLETED with artifact_url
      Client->>Web: GET /api/v1/voice/jobs/{job_id}/artifact
      Web->>API: Forward artifact request
      API->>Jobs: Check completed job and artifact metadata
      API->>Store: Open completed job artifact
      Store-->>API: UUID WAV
      API-->>Web: audio/wav + Cache-Control no-store
      Web-->>Client: WAV artifact
    end
  end
```

Every TTS conversion started by the Audio pipeline UI follows this managed
path. The browser creates a blob URL only after downloading the persisted
artifact, then uses it for playback and download. Artifact retrieval, waveform
decoding and playback are excluded from the displayed managed request duration.
The backend adapter buffers the complete upstream body; TTS is not streaming playback or
a time-to-first-byte measurement.

## Flow: Conversion Timings and Telemetry

```mermaid
flowchart TB
    subgraph request[Per-conversion timings]
      direction TB
        BrowserStart[Browser performance.now before first fetch] --> HTTP[Voice run request through Nginx and backend]
        HTTP --> ServiceStart[Backend perf_counter before upstream context entry]
        ServiceStart --> ServiceBody[Connect, upload, queue, process and receive complete body]
        ServiceBody --> ServiceMs[Calculate elapsed milliseconds]
        ServiceMs --> Valid{Successful payload validation?}
        Valid -->|Yes| JobField[service_round_trip_ms in completed job]
        Valid -->|No| NoMetric[Job FAILED; panel enters failed state]
        JobField --> Parsed[Browser reads completed job status]
        Parsed --> RequestMs[Browser elapsed milliseconds]
        RequestMs --> Panel[Persistent Voice performance panel]
        JobField --> TimingCheck{Timing present?}
        TimingCheck -->|Yes| Panel
        TimingCheck -->|Missing| Unavailable[Show -- for service round trip]
        Unavailable --> Panel
    end
    subgraph platform[Continuous host-wide telemetry]
      direction TB
        Host[CPU, memory, GPU and NPU] --> Collectors[Telegraf and hardware collectors inside Metrics Manager]
        Collectors --> Manager[Metrics Manager]
        Manager --> Proxy[Nginx proxies SSE /metrics/stream]
        Proxy --> Stream[MetricsProvider / useMetricsStream EventSource]
        Stream --> Redux[Redux latest metric samples]
        Redux --> Dashboard[MetricsDashboard with useMetrics and local useMetricHistory]
        Dashboard --> Charts[Platform metrics section; no video FPS or pipeline latency]
    end
```

- **Request duration:** browser first-fetch start through the completed managed
  job status, including polling. TTS artifact retrieval occurs after this
  interval. The value remains browser-local.
- **Service round trip:** backend adapter start through complete upstream body
  reception and local response construction; excludes browser transfer and
  subsequent payload validation/context cleanup. Includes transport,
  queueing and service processing, not only model inference.
- The intervals use independent monotonic clocks. No cross-machine timestamp
  subtraction or global last-request variable is needed.
- The Voice performance panel shows only the request-scoped timings returned in
  the completed job.
- Platform charts are live system-wide telemetry, not a frozen snapshot of a
  conversion and not resource attribution to a particular STT/TTS request.
- Voice does not query the services' global `last_ms` or `/v1/model-info` and does
  not report model inference time, chunk or segment counts, effective device,
  end-to-end conversational latency or time to first audio.

## Flow: Errors and Cancellation

```mermaid
flowchart TD
    Start[Start independent conversion; clear its previous result and timings] --> Active{Outcome}
    Active -->|Start request rejected by backend| StartError["HTTP 400, 404, 408, 409, 415, 422, 429 or 503"]
    Active -->|Upload above 200 MiB| TooLarge["HTTP 413 from Nginx as HTML, or from backend as JSON"]
    StartError --> UIError
    TooLarge --> UIError
    Active -->|202 with valid job_id| Accepted[Own accepted job and show run started]
    Accepted --> Poll[Poll Audio job status]
    Poll -->|CANCELLED| Cancelled[Show run cancelled notification]
    Poll -->|COMPLETED with expected result and still current| Apply[Apply transcript or download and apply TTS artifact]
    Poll -->|404 or COMPLETED without required result| Invalid[Clear pending job and report error]
    Invalid --> UIError
    Apply -->|Expected result applied| Complete[Show run completed notification]
    Poll -->|FAILED| JobFailed["Sanitized job error and error_code"]
    Poll -->|Status failure except 404| Resume[Retain job ID and offer Resume status checks or Stop job]
    Apply -->|Artifact request failure| Resume
    Resume -->|Resume status checks without another POST| Poll
    Resume -->|Stop job| StopApi
    JobFailed --> UIError[Display safe inline error and persistent failure notification]
    Upstream["Background job: upstream rejection, busy or unavailable service, 20-minute deadline or httpx timeout, invalid or oversized response"] -->|Sanitized category| JobFailed
    Active -->|Local recording or capture error| LocalError[Display safe inline error; no job notification]
    Active -->|Stop button| StopJob{Job already accepted?}
    StopJob -->|Yes| StopApi[DELETE /api/v1/jobs/audio/job_id cancels the backend task]
    StopApi -->|200 after cancellation and cleanup| Cancelled
    StopApi -->|409 for a paused terminal job| DiscardResult[Clear pending result and enable a new conversion; not cancellation]
    StopJob -->|No| Discard[AbortController discards pre-acceptance work]
    Active -->|Microphone Cancel| Abort[AbortController stops local recording]
    Active -->|Start replacement| Supersede[Abort and silently discard superseded response]
    Active -->|Navigate away| Unmount[Abort and silently discard on unmount]
```

Run requests return `202` as soon as the job is accepted. Only request
validation, unknown pipelines, variants or recordings, an unavailable
pipeline, oversized uploads, request deadlines and admission exhaustion produce
HTTP errors before acceptance; failed Voice initialization returns `503`.
Shutdown also returns `503`, whether detected before admission or after staging
but before job registration; only exhausted admission capacity returns `429`.
Everything that happens
while calling Audio Analyzer or Text to Speech happens inside the background
job: the job manager logs the job ID, exception type, category and upstream
status, and sets `FAILED` with a sanitized message and `error_code`.
Upstream HTTP `429` maps to `SERVICE_BUSY`; timeout exceptions and HTTP
`408`/`504` to `TIMEOUT`; HTTP `400`/`413`/`415`/`422` to `INPUT_REJECTED`;
connection failures, other non-success statuses and invalid/oversized responses
to `SERVICE_UNAVAILABLE`. Local failures use `INTERNAL_ERROR` and the generic
`Audio pipeline execution failed.`. Classification is typed, not message-based.

`SERVICE_BUSY` depends exclusively on an upstream HTTP `429`, not local
contention detection. The bundled speech services currently serialize inference
with locks instead of rejecting busy requests with `429`; that waiting counts
toward the upstream deadline and can result in `TIMEOUT`. TTS runtime failures
returning `503` are classified as `SERVICE_UNAVAILABLE`. ViPPET's admission-limit
`429` is a separate start-request rejection and does not create a failed job.

Stop on an accepted job cancels the managed backend task through
`AudioPipelineJobManager.cancel_job`: the job moves to `CANCELLED` without a
result, even if upstream cleanup subsequently raises an error. The in-flight
request to the upstream service is cancelled, and staged input and any
uncommitted artifact are removed. It cannot guarantee that an already-started
upstream inference stops. Navigating away does not cancel a managed job, which
can still finish and persist its WAV. Backend contexts
close resources on return or exceptions; their total upstream deadline is 20
minutes, with a 5-second connection timeout.

The browser has no global conversion timer. Start and artifact requests have
130-second deadlines and individual status requests have 15-second deadlines.
The backend bounds upload parsing and staging with a 120-second deadline;
cancellation waits for an in-progress staging copy to finish cleanup before
releasing its slot. A polling/download failure retains the job ID for explicit
resumption or cancellation. The UI never automatically retries a POST.
Status `404`, `FAILED`, `CANCELLED`, or a completed response missing its required
result clears the pending job instead of offering resumption.
If its response is lost, the accepted job remains discoverable on Jobs > Audio.
Nginx Voice read and send inactivity timeouts are 125 seconds. The ordering
of backend (120 seconds), proxy (125 seconds), and browser (130 seconds) limits
leaves time for a backend JSON `408` or accepted job ID to reach the UI.
This is a best-effort margin, not a delivery guarantee: timers start at different
points, Nginx measures inactivity, and connections can still fail.
Proxy-generated failures, such as the Nginx `413`
described in [Flow: Managed Speech to Text](#flow-managed-speech-to-text), use
Nginx's own response format.

## Implementation References

The tables below link to the source files on GitHub, grouped by area.

### Voice workflow (UI)

| File                                                                                                                                                                                                                              | Description               |
| --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------- |
| [`ui/src/features/voice/VoiceConversion.tsx`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/ui/src/features/voice/VoiceConversion.tsx)                     | Voice workflow            |
| [`ui/src/features/pipelines/PipelineVariantSelect.tsx`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/ui/src/features/pipelines/PipelineVariantSelect.tsx) | Pipeline variant selector |
| [`ui/src/features/voice/recording.ts`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/ui/src/features/voice/recording.ts)                                   | Recording adapter         |
| [`ui/src/features/voice/VoiceAudio.tsx`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/ui/src/features/voice/VoiceAudio.tsx)                               | Audio preview             |
| [`ui/src/features/voice/VoiceMetrics.tsx`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/ui/src/features/voice/VoiceMetrics.tsx)                           | Performance panel         |

### Jobs and API

| File                                                                                                                                                                                                  | Description                    |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------ |
| [`ui/src/pages/Jobs.tsx`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/ui/src/pages/Jobs.tsx)                                 | Jobs page                      |
| [`ui/src/pages/AudioJobDetail.tsx`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/ui/src/pages/AudioJobDetail.tsx)             | Audio job detail               |
| [`ui/src/components/Layout.tsx`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/ui/src/components/Layout.tsx)                   | Application layout and toaster |
| [`vippet/api/routes/voice.py`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/vippet/api/routes/voice.py)                       | Voice API adapter              |
| [`vippet/api/routes/jobs.py`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/vippet/api/routes/jobs.py)                         | Jobs API adapter               |
| [`vippet/api/dependencies/audio_jobs.py`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/vippet/api/dependencies/audio_jobs.py) | Voice availability dependency  |

### Audio pipeline management

| File                                                                                                                                                                                                                  | Description                |
| --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------- |
| [`vippet/managers/audio_pipeline_manager.py`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/vippet/managers/audio_pipeline_manager.py)         | Audio pipeline manager     |
| [`vippet/managers/audio_pipeline_job_manager.py`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/vippet/managers/audio_pipeline_job_manager.py) | Audio pipeline job manager |
| [`vippet/audio_assets.py`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/vippet/audio_assets.py)                                               | Managed Audio assets       |
| [`vippet/audio_service_client.py`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/vippet/audio_service_client.py)                               | Speech and sample HTTP     |
| [`vippet/audio_errors.py`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/vippet/audio_errors.py)                                               | Audio domain errors        |

### Models and pipeline definitions

| File                                                                                                                                                                                                          | Description                                               |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------- |
| [`ui/src/pages/Models.tsx`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/ui/src/pages/Models.tsx)                                     | Models page                                               |
| [`ui/src/features/models/useModelInstall.ts`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/ui/src/features/models/useModelInstall.ts) | Model installation hook                                   |
| [`vippet/api/routes/models.py`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/vippet/api/routes/models.py)                             | Model routes                                              |
| [`vippet/managers/model_manager.py`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/vippet/managers/model_manager.py)                   | Model manager                                             |
| [`vippet/models/voice-whisper-base.yaml`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/vippet/models/voice-whisper-base.yaml)         | Whisper catalog entry                                     |
| [`vippet/models/voice-speecht5.yaml`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/vippet/models/voice-speecht5.yaml)                 | SpeechT5 catalog entry                                    |
| [`vippet/pipelines/speech-to-text.yaml`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/vippet/pipelines/speech-to-text.yaml)           | Speech to Text pipeline definition with `required_models` |
| [`vippet/pipelines/text-to-speech.yaml`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/vippet/pipelines/text-to-speech.yaml)           | Text to Speech pipeline definition with `required_models` |
| [`vippet/db_seed.py`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/vippet/db_seed.py)                                                 | Catalog DB seeding                                        |

### Voice service model provisioning

| File                                                                                                                                                                                 | Description                       |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | --------------------------------- |
| [`microservices/audio-analyzer/utils/provision_models.py`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/microservices/audio-analyzer/utils/provision_models.py) | Audio Analyzer model provisioning |
| [`microservices/text-to-speech/utils/ensure_model.py`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/microservices/text-to-speech/utils/ensure_model.py)         | Text to Speech model provisioning |
| [`microservices/text-to-speech/utils/ensure_speecht5.py`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/microservices/text-to-speech/utils/ensure_speecht5.py)   | SpeechT5 preparation              |

### Metrics

| File                                                                                                                                                                                                                | Description         |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------- |
| [`ui/src/hooks/useMetricsStream.ts`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/ui/src/hooks/useMetricsStream.ts)                         | Metrics stream      |
| [`ui/src/hooks/useMetricHistory.ts`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/ui/src/hooks/useMetricHistory.ts)                         | Local chart history |
| [`ui/src/features/metrics/MetricsDashboard.tsx`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/ui/src/features/metrics/MetricsDashboard.tsx) | Shared dashboard    |

### Deployment

| File                                                                                                                                                              | Description           |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------- |
| [`ui/nginx.conf`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/ui/nginx.conf)             | Nginx routing         |
| [`compose.yml`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/compose.yml)                 | Compose configuration |
| [`compose.gpu.yml`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/compose.gpu.yml)         | GPU override          |
| [`compose.npu.yml`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/compose.npu.yml)         | NPU override          |
| [`compose.gpu-wsl.yml`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/compose.gpu-wsl.yml) | WSL GPU override      |
| [`Makefile`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/Makefile)                       | Make targets          |

### Tests

| File                                                                                                                                                                                                          | Description              |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------ |
| [`vippet/tests/unit/api_tests/voice_test.py`](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/tools/visual-pipeline-and-platform-evaluation-tool/vippet/tests/unit/api_tests/voice_test.py) | Backend regression tests |

### Related documentation

- [Voice user guide](../user-guide/voice-conversion.md)
- [System telemetry architecture](./metrics/system-performance.md)
