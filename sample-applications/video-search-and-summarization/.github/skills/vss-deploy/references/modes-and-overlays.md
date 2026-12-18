<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# VSS modes and Docker Compose overlays

Sources: `scripts/deploy.sh`, `docker/compose.base.yaml`, `docker/compose.summary.yaml`, `docker/compose.search.yaml`, `docker/compose.ui.yaml`, `docker/compose.ovms.yaml`, `docker/compose.vllm.yaml`, `docker/compose.gpu_ovms.yaml`, and `docker/compose.metrics-manager.yaml`.

`make deploy-<mode>` runs `scripts/deploy.sh` with the base, mode, UI and
backend overlays. All modes include `compose.mcp.yaml` and the `mcp` profile.
Use `make config-<mode>` to inspect the resolved configuration without startup.

Search, Dual UI and Unified UI also select `compose.search.vdms.yaml` by
default or `compose.search.milvus.yaml` with `VECTORDB_BACKEND=milvus`.

| Mode | Make command | Core overlays | Default backend and UI profiles | Principal services | UI URL(s) |
|---|---|---|---|---|---|
| Summary | `make deploy-summary` | `compose.base.yaml`, `compose.summary.yaml`, `compose.ui.yaml` | `ovms`, `singleton_summary_ui` | `nginx`, `pipeline-manager`, `postgres-service`, `minio-service`, `ovms-service`, `video-ingestion`, `audio-analyzer`, `rabbitmq-service`, `vss-singleton-ui` | `http://<host-ip>:12345/` |
| Search | `make deploy-search` | `compose.base.yaml`, `compose.search.yaml`, `compose.ui.yaml` | `ovms`, `singleton_search_ui` | `nginx`, `pipeline-manager`, `postgres-service`, `minio-service`, `video-search`, `vdms-vector-db`, `multimodal-dataprep`, `vector-retriever`, `multimodal-embedding-serving`, `vss-singleton-ui` | `http://<host-ip>:12345/` |
| Dual UI | `make deploy-dual` | `compose.base.yaml`, `compose.summary.yaml`, `compose.search.yaml`, `compose.ui.yaml` | `ovms`, `dual_ui` | base services plus summary services plus search services plus `vss-summary-ui` and `vss-search-ui` | Summary: `http://<host-ip>:12345/summary/`; Search: `http://<host-ip>:12345/search/`; root redirects to Summary |
| Unified UI | `make deploy-unified` | `compose.base.yaml`, `compose.summary.yaml`, `compose.search.yaml`, `compose.ui.yaml` | `ovms`, `singleton_unified_ui` | base services plus summary services plus search services plus `vss-singleton-ui`; search index is `video_summary_embeddings` | `http://<host-ip>:12345/` |

## Backend and acceleration variants

| Variant | Applies to | Env toggle | Additional overlay | Profiles | Effect |
|---|---|---|---|---|---|
| OVMS CPU default | Summary, Dual UI, Unified UI | leave `ENABLE_VLLM` unset/false; default `VLM_TARGET_DEVICE=CPU`, `LLM_TARGET_DEVICE=CPU` | `compose.ovms.yaml` | `ovms` | Starts `ovms-service` as a required, healthy dependency of `pipeline-manager` image `openvino/model_server:2026.5.1` on `${OVMS_HTTP_HOST_PORT}:80` and `${OVMS_GRPC_HOST_PORT}:81` (defaults `8300`, `9300`). |
| OVMS GPU | Summary, Dual UI, Unified UI | `VLM_TARGET_DEVICE` or `LLM_TARGET_DEVICE` contains `GPU` | `compose.ovms.yaml`, `compose.gpu_ovms.yaml` | `ovms` | Keeps `ovms-service` on `openvino/model_server:2026.5.1` (one image for CPU, GPU and NPU) and mounts `${DRI_MOUNT_PATH:-/dev/null}:/dev/dri`. |
| OVMS NPU | Summary, Dual UI, Unified UI | `LLM_TARGET_DEVICE=NPU` and a text-only NPU `OVMS_LLM_MODEL_NAME` | `compose.ovms.yaml`, `compose.npu_ovms.yaml` | `ovms` | A GPU VLM with an NPU LLM selects the GPU overlay instead of the NPU overlay. |
| vLLM CPU | Summary, Dual UI, Unified UI | `ENABLE_VLLM=true` | `compose.vllm.yaml` | `vllm` plus UI profile | Starts `vllm-cpu-service` image `${VLLM_IMAGE:-vllm/vllm-openai-cpu:v0.31.0}` on `${VLLM_HOST_PORT:-8200}:8000`; setup uses the selected VLM for captioning and final summary. |
| vLLM XPU/GPU (experimental) | Summary, Dual UI, Unified UI | `ENABLE_VLLM_GPU=true` | `compose.vllm.xpu.yaml` | `vllm-xpu` plus UI profile | Starts `vllm-xpu-service` and disables OVMS. Intended for supported Intel Arc Pro B-series hardware. |
| Search embedding GPU | Search, Dual UI | `ENABLE_EMBEDDING_GPU=true` | none | unchanged | `scripts/deploy.sh` sets `DATAPREP_EMBEDDING_DEVICE=GPU`; `multimodal-dataprep` and `multimodal-embedding-serving` mount `${DRI_MOUNT_PATH:-/dev/null}:/dev/dri`. Set `DATAPREP_DETECTION_DEVICE` independently. |
| Live metrics | Search, Dual UI, Unified UI | `ENABLE_METRICS_MANAGER=true` | `compose.metrics-manager.yaml` | unchanged | Starts `metrics-manager` on API port `9090` and Prometheus port `9273`; nginx proxies its health and SSE stream. |

## Service names and default host ports

| Service | Compose file | Default host port(s) from `scripts/deploy.sh` / compose | Purpose |
|---|---|---:|---|
| `nginx` | `compose.base.yaml`, `compose.ui.yaml` | `APP_HOST_PORT=12345` -> container `80` | Reverse proxy for UI, manager, datastore, OVMS routes. |
| `pipeline-manager` | `compose.base.yaml` plus mode overlays | `PM_HOST_PORT=3001` -> container `3000` | Orchestrates summary/search pipelines; health at container `/health`. |
| `postgres-service` | `compose.base.yaml` | `POSTGRES_HOST_PORT=5432` -> container `5432` | Pipeline database. |
| `minio-service` | `compose.base.yaml` | `MINIO_API_HOST_PORT=4001` -> `80`; `MINIO_CONSOLE_HOST_PORT=4002` -> `81` | Object storage and console. |
| `ovms-service` | `compose.summary.yaml`; GPU override in `compose.gpu_ovms.yaml` | `OVMS_HTTP_HOST_PORT=8300` -> `80`; `OVMS_GRPC_HOST_PORT=9300` -> `81` | OVMS VLM/LLM inference backend. |
| `vllm-cpu-service` | `compose.vllm.yaml` | `VLLM_HOST_PORT=8200` -> `8000` | vLLM CPU inference backend. |
| `vllm-xpu-service` | `compose.vllm.xpu.yaml` | backend-specific | Experimental vLLM XPU/GPU inference backend. |
| `video-ingestion` | `compose.summary.yaml` | `EVAM_PIPELINE_HOST_PORT=8090` -> `8080` | Video ingestion/object detection pipeline. |
| `audio-analyzer` | `compose.summary.yaml` | `AUDIO_HOST_PORT=8999` -> `8000` | Whisper audio analysis. |
| `rabbitmq-service` | `compose.summary.yaml` | `5672`, `15672`, `1883` | AMQP, management UI, MQTT. |
| `video-search` | `compose.search.yaml` | `VS_HOST_PORT=7890` -> `8000` | Search API/microservice. |
| `vdms-vector-db` | `compose.search.vdms.yaml` | `VDMS_VDB_HOST_PORT=55555` -> `55555` | VDMS vector DB. Started only when `VECTORDB_BACKEND=vdms` (the default). |
| `multimodal-dataprep` | `compose.search.yaml` | `MM_DATAPREP_HOST_PORT=6016` -> `8000` | Frame extraction, object detection, embedding prep. |
| `vector-retriever` | `compose.search.yaml` | `VECTOR_RETRIEVER_HOST_PORT=6008` -> `8000` | Vector similarity search; `video-search` delegates all queries here. |
| `multimodal-embedding-serving` | `compose.search.yaml` | `EMBEDDING_SERVER_PORT=9777` -> `8000` | Embedding service; API endpoint `http://multimodal-embedding-serving:8000/embeddings`. |
| `vss-singleton-ui` | `compose.ui.yaml` | behind nginx | Single Summary, Search, or Unified UI. |
| `vss-summary-ui`, `vss-search-ui` | `compose.ui.yaml` | behind nginx | Separate Dual UI frontends. |
| `metrics-manager` | `compose.metrics-manager.yaml` | `9090:9090`, `9273:9273` | Optional live metrics REST/SSE service. |

The model-download container is not part of the final Compose stack.
`scripts/deploy.sh` starts it transiently on `127.0.0.1:${MODEL_DOWNLOAD_HOST_PORT:-8640}`
only when summary-path model artifacts are missing, then removes it before
starting the services above.

Each Make invocation computes model aliases in a fresh subprocess.

## Index and UI behavior

- Summary mode unsets `VS_INDEX_NAME` and sets `APP_SUMMARY_FEATURE=FEATURE_ON`, `APP_SEARCH_FEATURE=FEATURE_OFF`.
- Search mode sets `VS_INDEX_NAME=video_frame_embeddings`, `APP_SUMMARY_FEATURE=FEATURE_OFF`, `APP_SEARCH_FEATURE=FEATURE_ON`.
- Dual UI sets `VS_INDEX_NAME=video_frame_embeddings` and uses `config/nginx/dual_ui.conf`.
- Unified UI sets `EMBEDDING_MODEL_NAME=${TEXT_EMBEDDING_MODEL}`, `VS_INDEX_NAME=video_summary_embeddings`, `APP_FEATURE_MUX=SUMMARY_SEARCH`, and uses `config/nginx/singleton_ui.conf`.

## Live RTSP stream ingestion

Registering live cameras for continuous indexing is gated per mode by
`UI_LIVE_STREAMS_FEATURE` (the UI button) and `LIVE_STREAM_ENABLED` (the
dataprep backend). `scripts/deploy.sh` sets both together so they cannot disagree.

| Mode | `UI_LIVE_STREAMS_FEATURE` | `LIVE_STREAM_ENABLED` | Why |
|---|---|---|---|
| Summary | `FEATURE_OFF` | n/a | `compose.search.yaml` is not loaded, so dataprep is not deployed |
| Search | `FEATURE_ON` | `true` | multimodal embedding model indexes video frames |
| Dual UI | `FEATURE_ON` | `true` | same as Search |
| Unified UI | `FEATURE_OFF` | `false` | text-only embedding model - it indexes summary text and cannot embed live frames |

Make determines these values from the deployment mode. Setting them in
the shell or `ENV_FILE` does not override the mode.

`LIVE_RETENTION_HOURS` (default `24`) bounds how long live footage and its
embeddings are kept. Set it to `0` to keep everything - a 24/7 camera then
grows the index and object store without bound.
`LIVE_RETENTION_SWEEP_MINUTES` (default `15`) controls how often expired data
is removed when retention is enabled; it must be positive.

`LIVE_STREAM_MAX_CONCURRENT` (default `8`, Helm
`multimodaldataprep.liveStream.maxConcurrent`) caps how many cameras ingest at
once; registering another returns `503` until one is paused or deleted.

In Summary mode the Pipeline Manager `/streams` routes still exist but return
`503` because `SEARCH_DATAPREP_ENDPOINT` is `""`. That is expected, not a fault.
