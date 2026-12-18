# VSS environment variables

Sources: `setup.sh`, `.env.example`, `docker/compose.*.yaml`, `README.md`, `docs/user-guide/get-started.md`, `docs/user-guide/get-started/system-requirements.md`, and `docs/user-guide/build-from-source.md`. Deployment reads the shell environment. The checked-in `.env.example` is a general application template, but this skill uses `vss.config` plus the generated `$VSS_CREDENTIALS_FILE` (default `${XDG_CONFIG_HOME:-$HOME/.config}/vss/vss.credentials`) because they track the current per-component device variables while keeping credentials outside the checkout. If using a copied `.env` manually, source it before exporting credentials because its empty credential assignments overwrite existing values.

## Required before starting containers

`setup.sh` validates these unless the command is `--stop`, `--clean-data`, or config-only.

| Variable | Required when | What it controls |
|---|---|---|
| `MINIO_ROOT_USER` | all deployment modes | MinIO username; passed to `minio-service`, `pipeline-manager`, `video-ingestion`, `audio-analyzer`, `multimodal-dataprep`. |
| `MINIO_ROOT_PASSWORD` | all deployment modes | MinIO password/secret key. |
| `POSTGRES_USER` | all deployment modes | PostgreSQL user for `postgres-service` and `pipeline-manager`. |
| `POSTGRES_PASSWORD` | all deployment modes | PostgreSQL password. |
| `RABBITMQ_USER` | all deployment modes | RabbitMQ user for `rabbitmq-service`, `pipeline-manager`, `video-ingestion`. |
| `RABBITMQ_PASSWORD` | all deployment modes | RabbitMQ password. |
| `VLM_MODEL_NAME` | Summary, Dual UI, Unified UI | VLM model source for captioning/summarization. In vLLM mode it is also the final-summary model. |
| `ASR_MODEL` | Summary, Dual UI, Unified UI | Audio-analyzer Whisper model (single model per instance): `whisper-{tiny,base,small,medium,large}`. Maps to `AUDIO_ANALYZER__MODELS__ASR__NAME`. |
| `OD_MODEL_NAME` | Summary, Dual UI, Unified UI | Hugging Face `OpenVINO/<repo>` detection model, downloaded as-is (no conversion) to `ov_models/object-detection/huggingface/<OpenVINO_repo>/`. Any other value is not supported and setup fails with an error. |
| `MULTIMODAL_EMBEDDING_MODEL` | Search, Dual UI | Model for video frame embeddings; assigned to `EMBEDDING_MODEL_NAME`. |
| `TEXT_EMBEDDING_MODEL` | Unified UI | Text embedding model for summary-text search; assigned to `EMBEDDING_MODEL_NAME`. |
| `DATAPREP_DETECTION_MODEL` | Search, Dual UI | Hugging Face OpenVINO detection model for `multimodal-dataprep` object crops (`MM_DATAPREP_DETECTION_MODEL_NAME`), e.g. `OpenVINO/yolox_s-int8-ov` (also verified on CPU/GPU/NPU: `OpenVINO/yolox_tiny-fp16-ov`, `OpenVINO/yolox_l-int8-ov`, `OpenVINO/YOLO11n-fp16-ov`); only `OpenVINO/<repo>` ids are accepted (see <https://huggingface.co/OpenVINO>). No default; only the selected model is downloaded on first use, if not already in the `docker_dataprep-detection-models` volume. Review the model card license (e.g. YOLOX Apache-2.0, YOLO11 AGPL-3.0). Not required when `ENABLE_OBJECT_DETECTION=false`; Unified UI always runs dataprep without detection (summary text only). |
| `DATAPREP_DETECTION_CLASSES` | optional for Search, Dual UI | Comma-separated class filter (`MM_DATAPREP_DETECTION_CLASSES`), e.g. `person,car`; case-insensitive, must match the model's labels. Empty (default) keeps all classes. |
| `OVMS_LLM_MODEL_NAME` | optional for modes with summary | Dedicated OVMS final-summary LLM model. Split mode is selected when the effective LLM model, target device, or compression differs from the VLM; otherwise OVMS reuses the VLM. |

## Audio Analyzer (ASR) knobs

`ASR_MODEL` is required (listed in the table above). The remaining knobs are
optional — the `audio-analyzer` 2026.x image ships a baked `config.yaml` and these
override individual ASR settings on top of it (mapped to
`AUDIO_ANALYZER__<SECTION>__<KEY>`), each with a default.

| Variable | Default | Maps to | What it controls |
|---|---|---|---|
| `ASR_DEVICE` | `CPU` | `AUDIO_ANALYZER__MODELS__ASR__DEVICE` | ASR device: `CPU` \| `GPU` \| `NPU`. |
| `ASR_WEIGHT_FORMAT` | `fp32` | `AUDIO_ANALYZER__MODELS__ASR__WEIGHT_FORMAT` | OpenVINO export precision: `int8` \| `fp16` \| `fp32`. |
| `ASR_DIARIZATION` | `false` | `AUDIO_ANALYZER__MODELS__ASR__DIARIZATION` | Enable speaker diarization (also export `HF_TOKEN`). |
| `AUDIO_SENTIMENT_ENABLED` | `false` | `AUDIO_ANALYZER__SENTIMENT__ENABLED` | Enable parallel voice sentiment analysis. |
| `HF_TOKEN` | unset | `HF_TOKEN` | HuggingFace token; required only when `ASR_DIARIZATION=true` (gated pyannote models). |

## Proxy and image registry

| Variable | Default / behavior | What it controls |
|---|---|---|
| `http_proxy`, `https_proxy`, `no_proxy` | no default | Passed into nearly every service. Compose appends internal names such as `pipeline-manager`, `minio-service`, `ovms-service`, `multimodal-dataprep`, `vector-retriever`, `multimodal-embedding-serving`, and `localhost` to `no_proxy`. |
| `REGISTRY_URL` | empty | `setup.sh` trims/adds a trailing slash, combines with `PROJECT_NAME`, and exports `REGISTRY`. |
| `PROJECT_NAME` | empty | Also normalized with trailing slash before composing `${REGISTRY_URL}${PROJECT_NAME}`. |
| `REGISTRY` | derived | Prefix for images such as `${REGISTRY:-}pipeline-manager:${TAG:-latest}`. |
| `TAG` | `latest` in `setup.sh`; docs example `2026.3.0-rc1` | Image tag for app images. |
| `PULL_ALWAYS` | `false` | `true` (or `setup.sh --pull-always` / `--force-pull`) adds `--pull always` to Compose `up` and to the model-download `docker run`, refreshing cached moving tags such as `latest`. Only `true`/`false`/`1`/`0` are accepted; ignored for `config`, `--stop`, `--clean-data`, and `--setenv`. |

## Model download service

For a summary-capable deployment, `setup.sh` checks the host-backed
`ov_models/` tree before starting Compose. If an OD artifact or an OVMS
VLM/LLM artifact is missing, it starts a transient model-download REST service,
submits the required jobs, persists failed logs, and removes the service
container. The OD model and the OVMS models use separate containers with only
the plugin each needs (`huggingface` for OD, `openvino` for VLM/LLM). Both
groups are always attempted, so a failure in one does not block the other, and
a re-run downloads only what is still missing.

For an `OpenVINO/*` model whose repo name carries a precision (for example
`-int8-ov`), `setup.sh` uses that precision instead of
`VLM/LLM_COMPRESSION_WEIGHT_FORMAT`. `-nf4-ov` repos are rejected because
model-download cannot fetch them.

| Variable | Default | What it controls |
|---|---|---|
| `MODEL_DOWNLOAD_IMAGE` | `intel/model-download:${MODEL_DOWNLOAD_TAG:-mcp-rc}` | Full image reference for the transient model-download service. |
| `MODEL_DOWNLOAD_TAG` | `mcp-rc` | Fallback tag when `MODEL_DOWNLOAD_IMAGE` is unset. |
| `MODEL_DOWNLOAD_OVMS_TAG` | `v2026.5.1` | OVMS release used by the OpenVINO export plugin. |
| `MODEL_DOWNLOAD_HOST_PORT` | `8640` | Loopback-only REST port while setup downloads models. |
| `MODEL_DOWNLOAD_JOB_TIMEOUT` | `5400` | Per-job timeout in seconds; `0` disables the wall-clock limit. |
| `OVMS_MS_DOWNLOAD_PATH` | `ovms` | Subdirectory under `ov_models/` containing `config.json` and `openvino_models/`. |
| `HUGGINGFACE_TOKEN`, `HUGGINGFACEHUB_API_TOKEN` | unset | Optional token forwarded as `HF_TOKEN`; the first non-empty value is used. |

OVMS exports are stored under
`ov_models/ovms/openvino_models/<device>/<precision>/<source-model>` and
registered in `ov_models/ovms/config.json`. Failed model-download logs are
written to `ov_models/model-download-*.log`.

## Common ports and hosts set by `setup.sh`

| Variable | Default | Service / use |
|---|---:|---|
| `APP_HOST_PORT` | `12345` | nginx external UI/proxy port. |
| `HOST_IP` | `ip route get 1 | awk '{print $7}'` | Printed in UI URLs and used in UI `no_proxy`. |
| `PM_HOST_PORT`, `PM_HOST` | `3001`, `pipeline-manager` | Pipeline Manager host port/name. |
| `OVMS_HTTP_HOST_PORT`, `OVMS_GRPC_HOST_PORT`, `OVMS_HOST` | `8300`, `9300`, `ovms-service` | OVMS REST/gRPC exposure and internal host. |
| `VLLM_HOST_PORT`, `VLLM_HOST`, `VLLM_ENDPOINT` | `8200`, `vllm-cpu-service`, `http://vllm-cpu-service:8000/v1` | vLLM service and OpenAI-compatible endpoint. |
| `EVAM_PIPELINE_HOST_PORT`, `EVAM_HOST` | `8090`, `video-ingestion` | Video ingestion API. |
| `AUDIO_HOST_PORT`, `AUDIO_HOST`, `AUDIO_ENDPOINT` | `8999`, `audio-analyzer`, `http://audio-analyzer:8000` | Audio Analyzer. |
| `RABBITMQ_AMQP_HOST_PORT`, `RABBITMQ_MANAGEMENT_UI_HOST_PORT`, `RABBITMQ_MQTT_HOST_PORT`, `RABBITMQ_HOST` | `5672`, `15672`, `1883`, `rabbitmq-service` | RabbitMQ. |
| `POSTGRES_HOST_PORT`, `POSTGRES_DB`, `POSTGRES_HOST` | `5432`, `video_summary_db`, `postgres-service` | PostgreSQL. |
| `MINIO_API_HOST_PORT`, `MINIO_CONSOLE_HOST_PORT`, `MINIO_HOST` | `4001`, `4002`, `minio-service` | MinIO API/console. |
| `VDMS_VDB_HOST_PORT`, `VDMS_VDB_HOST` | `55555`, `vdms-vector-db` | VDMS vector DB. |
| `MM_DATAPREP_HOST_PORT`, `MM_DATAPREP_HOST`, `MM_DATAPREP_ENDPOINT` | `6016`, `multimodal-dataprep`, `http://multimodal-dataprep:8000` | Search data preparation service (`multimodal-dataprep`). |
| `VECTOR_RETRIEVER_HOST_PORT` | `6008` | Vector Retriever service; `video-search` delegates all similarity search to it at `http://vector-retriever:8000/query`. Backend flavor (`vector-retriever-vdms`/`vector-retriever-milvus`) is baked at build time from `VECTORDB_BACKEND`. |
| `VS_HOST_PORT`, `VS_HOST`, `VS_ENDPOINT` | `7890`, `video-search`, `http://video-search:8000` | Video Search service. |
| `EMBEDDING_SERVER_PORT`, `MULTIMODAL_EMBEDDING_HOST`, `MULTIMODAL_EMBEDDING_ENDPOINT` | `9777`, `multimodal-embedding-serving`, `http://multimodal-embedding-serving:8000/embeddings` | Embedding service. |

## Summarization backend and model controls

Derived settings: `setup.sh` works out these from other settings: `PM_VLM_CONCURRENT`, `PM_LLM_CONCURRENT`, `PM_MULTI_FRAME_COUNT`, the `PM_*_MAX_COMPLETION_TOKENS` limits, `PM_LLM_MAX_CONTEXT_LENGTH`, `LLM_TARGET_DEVICE`, the `*_COMPRESSION_WEIGHT_FORMAT` variables, `VSS_IP`, `PM_PUBLIC_BASE_URL`, `SDK_USE_OPENVINO`, `DATAPREP_EMBEDDING_DEVICE`, `EMBEDDING_USE_OV` and `VIDEO_FRAME_BATCH_SIZE`. A non-empty value in the environment is kept as an override; an empty or unset value is derived. The resolved values reach Compose through the generated `docker/.derived.env` (passed as `--env-file`) instead of the shell. When `setup.sh` finishes, each of these variables is restored to the user's own value or unset, so a later run in the same shell derives them again (for example after switching `VLM_TARGET_DEVICE` from `CPU` to `GPU`). To run a Compose command by hand with the same values, add the `--env-file` arguments shown in the `Running Docker command` line. A shell that ran an older `setup.sh` may still export the old derived values; `unset` them or open a new terminal.

| Variable | Default | What it controls |
|---|---|---|
| `ENABLE_VLLM` | `false` | When `true`, `setup.sh` uses `compose.vllm.yaml` (which sets `USE_VLLM=CONFIG_ON`), profile `vllm`, and ignores a separate OVMS LLM model. |
| `USE_VLLM` | `CONFIG_OFF` unless vLLM enabled | Set by the Compose files for `pipeline-manager`; not a user setting. |
| `VLM_TARGET_DEVICE` | `CPU` | OVMS VLM target: CPU, GPU or HETERO forms. NPU is not supported for the VLM (one image per request). If contains `GPU`, setup adds `compose.gpu_ovms.yaml`. |
| `LLM_TARGET_DEVICE` | `VLM_TARGET_DEVICE` when `OVMS_LLM_MODEL_NAME` is unset, else `CPU` | OVMS final-summary LLM target; if contains `GPU`, setup adds `compose.gpu_ovms.yaml`. |
| `VLM_COMPRESSION_WEIGHT_FORMAT` | auto: `int8` for CPU, `int4` for GPU | OVMS export weight format for VLM unless overridden. Ignored for pre-converted `OpenVINO/*-<fmt>-ov` repos. |
| `LLM_COMPRESSION_WEIGHT_FORMAT` | auto: `int8` for CPU, `int4` for GPU/NPU | OVMS export weight format for LLM unless overridden. |
| `OVMS_CACHE_SIZE_GB` | dynamic | Overrides computed OVMS KV cache size; must be a positive integer. |
| `OVMS_MAX_NUM_SEQS` | `max(16, PM_VLM_CONCURRENT + PM_LLM_CONCURRENT)` | OVMS `max_num_seqs` in `graph.pbtxt`; written on download and patched into existing graphs. Keeps hybrid linear-attention models (e.g. Qwen3.5) within the KV cache budget; must be a positive integer. |
| `OVMS_NPU_MAX_PROMPT_LEN` | `8192` | Max prompt tokens written to `graph.pbtxt` `plugin_config` (`MAX_PROMPT_LEN`) of a text-only OVMS LLM on NPU; must be > 512. With `LLM_TARGET_DEVICE=NPU` an unset `PM_LLM_MAX_CONTEXT_LENGTH` becomes `(value - 256) * 2`. A vision-language model serving the LLM role on NPU is rejected. |
| `OVMS_NPU_MIN_RESPONSE_LEN` | `1024` | Response tokens reserved beyond the prompt (`MIN_RESPONSE_LEN`) for an OVMS LLM on NPU; longer output is cut without an error. With `LLM_TARGET_DEVICE=NPU` an unset `PM_SUMMARIZATION_MAX_COMPLETION_TOKENS` takes this value. |
| `OVMS_ALLOWED_MEDIA_DOMAINS` | `${MINIO_HOST},localhost` | Passed to `ovms-service --allowed_media_domains`. |
| `PM_SUMMARIZATION_MAX_COMPLETION_TOKENS` | `4000`; `OVMS_NPU_MIN_RESPONSE_LEN` when unset and the OVMS LLM is on NPU | Pipeline manager final-summary max completion tokens. |
| `PM_CAPTIONING_MAX_COMPLETION_TOKENS` | `1024`, changed to `256` in defaulted vLLM mode | Captioning token limit. |
| `PM_LLM_MAX_CONTEXT_LENGTH` | `90000`; `(OVMS_NPU_MAX_PROMPT_LEN - 256) * 2` when unset and the OVMS LLM is on NPU | Pipeline manager LLM prompt budget in characters. |
| `PM_LLM_CONCURRENT` | OVMS: `1` when the LLM is on CPU or NPU, else `2`; `1` for vLLM/vLLM-XPU | LLM request concurrency. Shared VLM/LLM models use the VLM limit. |
| `PM_VLM_CONCURRENT` | OVMS: `2` for a CPU VLM, `8` for GPU/HETERO GPU, else `4`; `1` for vLLM/vLLM-XPU | VLM request concurrency. |
| `PM_INGEST_CONCURRENT` | `2` | Summaries ingesting at once; later requests wait in a queue with a position. |
| `PM_QUEUE_POLICY` | `fair` | Caption scheduling across summaries: `fair` (round-robin) or `fifo` (oldest request first). |
| `PM_INFERENCE_MAX_RETRIES` | `3` | Retries, with backoff, for a failed caption, summary, or ingestion start before it is marked failed. |
| `PM_MULTI_FRAME_COUNT` | `12`; `6` when unset and the OVMS VLM is not on CPU | Multi-frame captioning count. |
| `PM_AUDIO_USE_FULL_TRANSCRIPT_SUMMARY` | `true` in compose | Enables full-transcript summary injection by default. |
| `PM_PRODUCE_FINAL_SUMMARY` | `true` | Whether Pipeline Manager produces final summary. |
| `PM_PUBLIC_BASE_URL` | `http://$HOST_IP:$APP_HOST_PORT` (set by `setup.sh`) | Externally reachable gateway URL used in links Pipeline Manager returns, such as `POST /search/images` `imageUrl`. If empty, it is derived from request `Host`/`X-Forwarded-*` headers. |
| `HUGGINGFACE_TOKEN`, `HUGGINGFACEHUB_API_TOKEN` | unset | Optional token for gated model download. The model-download service accepts either; vLLM uses `HUGGINGFACE_TOKEN`. |

## vLLM-specific controls

`compose.vllm.yaml` starts `vllm-cpu-service` and passes these variables.

| Variable | Default | What it controls |
|---|---|---|
| `VLLM_IMAGE` | `vllm/vllm-openai-cpu:v0.31.0` | vLLM CPU image. |
| `VLLM_CPU_KVCACHE_SPACE` | `48` | CPU KV cache space. |
| `VLLM_LOGGING_LEVEL` | `INFO` | vLLM logging level. |
| `VLLM_DTYPE` | `bfloat16` | `--dtype`. |
| `VLLM_BLOCK_SIZE` | `128` | `--block-size`. |
| `VLLM_MAX_NUM_BATCHED_TOKENS` | `2048` | `--max-num-batched-tokens`. |
| `VLLM_MAX_NUM_SEQS` | `256` | `--max-num-seqs`. |
| `VLLM_MAX_MODEL_LEN` | `32000` | `--max_model_len`. |
| `VLLM_TENSOR_PARALLEL_SIZE` | `1` | `--tensor-parallel-size`. |

## Search and embedding controls

| Variable | Default | What it controls |
|---|---|---|
| `VS_INDEX_NAME` | set by mode | `video_frame_embeddings` for Search/Dual; `video_summary_embeddings` for Unified. |
| `VS_WATCHER_DIR` | `$PWD/data` | Host directory mounted into `video-search` at `/tmp/watcher-dir`; setup creates it. |
| `VS_DELETE_PROCESSED_FILES` | `false` | Whether `video-search` deletes processed files. |
| `VS_INITIAL_DUMP` | `false` | Initial watcher dump. |
| `VS_WATCH_DIRECTORY_RECURSIVE` | `false` | Recursive directory watch. |
| `VS_DEBOUNCE_TIME` | `10` | Watch debounce time. |
| `VECTORDB_BACKEND` | `vdms` | Selects the vector DB backend (`vdms` or `milvus`) for both `multimodal-dataprep` writes and the `vector-retriever` flavor used at query time. |
| `VDB_METRIC_TYPE`, `VDB_INDEX_TYPE` | `IP`, `FLAT` | Distance metric and index type; must match between `multimodal-dataprep` and `vector-retriever`. |
| `ENABLE_EMBEDDING_GPU` | unset/false | If `true`, setup sets `DATAPREP_EMBEDDING_DEVICE=GPU`. |
| `DATAPREP_EMBEDDING_DEVICE` | `CPU` | Device for in-process embedding in `multimodal-dataprep`. |
| `DATAPREP_DETECTION_DEVICE` | `CPU` | Device for object detection in `multimodal-dataprep` (`CPU`, `GPU` or `NPU`; per-model NPU support: [OpenVINO supported models](https://docs.openvino.ai/nightly/documentation/compatibility-and-support/supported-models.html)). |
| `MME_EMBEDDING_DEVICE` | `CPU` | Device for `multimodal-embedding-serving` (used by `vector-retriever` to embed queries). |
| `SDK_USE_OPENVINO` | `true` | OpenVINO use for in-process `multimodal-dataprep` embedding; forced true by GPU/NPU configuration. |
| `EMBEDDING_DEVICE` | `$MME_EMBEDDING_DEVICE` | Device passed to `multimodal-embedding-serving`. |
| `EMBEDDING_USE_OV` | `$SDK_USE_OPENVINO` | OpenVINO use for embedding server. |
| `OV_MODELS_DIR`, `EMBEDDING_OV_MODELS_DIR` | `/app/ov_models` | OpenVINO model cache mount paths. |
| `OV_PERFORMANCE_MODE` | `THROUGHPUT` | OpenVINO performance mode. |
| `FRAME_INTERVAL` | `15` | Frame sampling interval. |
| `ENABLE_OBJECT_DETECTION` | `true` | Enable object detection in dataprep. |
| `DETECTION_CONFIDENCE` | `0.85` | Detection threshold. |
| `ROI_CONSOLIDATION_ENABLED` | `false` | Enable ROI consolidation. |
| `ROI_CONSOLIDATION_IOU_THRESHOLD` | `0.2` | ROI grouping threshold. |
| `ROI_CONSOLIDATION_CLASS_AWARE` | `false` | Merge only same class when true. |
| `ROI_CONSOLIDATION_CONTEXT_SCALE` | `0.2` | Expand merged ROI. |
| `MM_DATAPREP_LOG_LEVEL` | `INFO` | Data prep log level. |
| `EMBEDDING_BATCH_SIZE` | `32` | Embedding batch size. |
| `MAX_PARALLEL_WORKERS` | empty | Optional data prep worker limit. |
| `AGGREGATION_ENABLED` | `true` | Frame-to-video aggregation. |
| `AGGREGATION_SEGMENT_DURATION` | `8` | Segment duration. |
| `AGGREGATION_MIN_GAP` | `0` | Merge gap. |
| `AGGREGATION_MAX_RESULTS` | `20` | Aggregated result limit. |
| `AGGREGATION_INITIAL_K` | `1000` | Initial vector search K. |
| `AGGREGATION_CONTEXT_SEEK_OFFSET_SECONDS` | `0` | Context seek offset. |
| `LIVE_RETENTION_SWEEP_MINUTES` | `15` | Minutes between live retention sweeps; must be positive. Passed to DataPrep as `MM_DATAPREP_LIVE_RETENTION_SWEEP_MINUTES`. |
| `LIVE_STREAM_MAX_CONCURRENT` | `8` | Maximum live RTSP streams ingesting at once (`MM_DATAPREP_LIVE_STREAM_MAX_CONCURRENT` in `multimodal-dataprep`). Further registrations return `503`. |
| `MM_DATAPREP_PIPELINE_STALL_TIMEOUT_S` | `300` | Fails a DataPrep video ingestion when no pipeline stage makes progress for this many seconds (for example a GPU hang), instead of leaving it in progress forever. `0` disables the watchdog. |
| `SEARCH_MIN_PEAK_SCORE` | `0` | Default minimum peak score (0-1) for search; frames below it are dropped at retrieval. `0` disables the filter. Passed to `pipeline-manager` and `video-search`; a request's `minPeakScore` overrides it. |

## UI and telemetry controls

| Variable | Default | What it controls |
|---|---|---|
| `NGINX_UI_CONFIG` | set by mode | `config/nginx/singleton_ui.conf` for single UI modes; `config/nginx/dual_ui.conf` for Dual UI. |
| `UI_PM_ENDPOINT` | `/manager` | UI backend endpoint when using nginx. |
| `UI_ASSETS_ENDPOINT` | `/datastore` | UI asset/datastore endpoint when using nginx. |
| `CONFIG_SOCKET_APPEND` | unset; UI defaults `CONFIG_OFF` | Set to `CONFIG_ON` if nginx is not used, per setup comment. |
| `APP_FEATURE_MUX` | set by mode | `ATOMIC` for singleton summary/search; `SUMMARY_SEARCH` for Unified. |
| `APP_SUMMARY_FEATURE` | set by mode | UI summary feature flag. |
| `APP_SEARCH_FEATURE` | set by mode | UI search feature flag. |
| `APP_MAP_FEATURE` | `FEATURE_OFF` | `FEATURE_ON` shows the Geo Spatial Map View in the search UI. |
| `MAP_TILE_URL` | empty (OpenStreetMap) | Map tile URL template with `{z}`, `{x}`, `{y}`. |
| `GEO_API_URL` | empty | Optional locations API; the locations file is used until it answers. |
| `GEO_INTERSECTIONS_FILE` | `../config/geo-intersections.json` | Locations file mounted into Pipeline Manager. |
| `GEO_REFRESH_MS` | `60000` | Locations refresh interval. |
| `GEO_TIMEOUT_MS` | `3000` | Locations API request timeout. |
| `ENABLE_METRICS_MANAGER` | `false` | Adds `compose.metrics-manager.yaml` in search-enabled modes when `true`. |
| `METRICS_MANAGER_HOST_PORT` | `9090` | Metrics Manager REST/SSE API host port. |
| `METRICS_MANAGER_PROMETHEUS_HOST_PORT` | `9273` | Metrics Manager Prometheus host port. |
| `MM_DATAPREP_METRICS_MANAGER_TIMEOUT_SECONDS` | `2` | Timeout for DataPrep metrics publishing. |
| `OTLP_TRACE_URL` | empty | Pipeline Manager telemetry trace URL. |
