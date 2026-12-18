<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Video Search and Summarization — AI agents

## Canonical Instructions

Use this file as the canonical router for coding agents. Keep tool-specific
files such as `AGENTS.md`, `CLAUDE.md`, and `.cursor/rules/vss.mdc` as short
pointers to this file.

## What This Repo Is

Video Search and Summarization (VSS) is a foundational Intel sample application
that summarizes and natural-language-searches video using VLMs, multimodal
embeddings, and audio analysis, designed to run **locally** on Intel hardware.
It ships as a multi-service Docker Compose stack fronted by an nginx gateway,
with a NestJS **Pipeline Manager** as the central orchestrator/API. Deeper
user docs live under [`docs/`](../docs/); this file is the agent-facing map.

## Deployment Modes

VSS deploys in four modes via `Makefile` (backed by `scripts/deploy.sh`; no script
sourcing is required, and exported shell env vars always beat `.env`):

| Mode | Command | What runs |
|---|---|---|
| Summary | `make deploy-summary` | Summarization pipeline + summary UI |
| Search | `make deploy-search` | Embedding/index/search + search UI |
| Dual UI | `make deploy-dual` | Both, with separate UIs |
| Unified UI | `make deploy-unified` | Search over summary text in one UI |

Other lifecycle targets: `make config-{summary,search,dual,unified}` (render
resolved Compose config without starting), `make status`, `make logs`
(`SERVICE=<name>` optional), `make health-check`, `make stop`, `make clean-data`,
`make init-env`, `make test-functional`, `make test-setup`, `make help`. Use the
`vss-deploy` skill to drive these. Every deployment also starts the **MCP tool
server** (`docker/compose.mcp.yaml`); `make stop` brings it down with the stack.

## Architecture at a Glance

All external traffic enters through **nginx** on host port `APP_HOST_PORT`
(default **`12345`**). The Pipeline Manager API is reachable under the
`/manager/...` prefix (e.g. `GET /manager/health`); UIs are served from the same
gateway. Core services (see `docker/compose.*.yaml`):

- **nginx** — gateway/reverse proxy; the only port agents should target.
- **pipeline-manager** — NestJS orchestrator; owns the `/manager` REST API.
- **vss-summary-ui** / **vss-search-ui** / **vss-singleton-ui** — React UI
  (two containers in Dual UI mode, one otherwise).
- **video-search** (`search-ms/`) — Python query orchestration and
  frame-to-video aggregation (search path).
- **multimodal-dataprep** — ingests uploaded videos and live RTSP cameras into
  the vector index; **multimodal-embedding-serving** — embedding models;
  **vector-retriever** — vector similarity search over **vdms-vector-db** or
  Milvus (`VECTORDB_BACKEND`).
- **video-ingestion** — frame extraction / ingestion pipeline (summary path).
- **audio-analyzer** — audio transcription/analysis (summary path).
- **ovms-service** / **vllm-cpu-service** / **vllm-xpu-service** — model
  serving (OpenVINO Model Server or vLLM) for VLM/LLM inference.
- **postgres-service**, **minio-service**, **rabbitmq-service** — metadata DB,
  object storage, and the work queue.
- **mcp-server** — MCP tool server; **metrics-manager** — optional live
  CPU/GPU/NPU metrics (`ENABLE_METRICS_MANAGER=true`).

## Repository Map

| Path | Contents |
|---|---|
| `Makefile` | Public entrypoint for deployment, tests and image operations (`make build`, `make build-deps`, `make push`). |
| `scripts/` | `env.sh` loads settings, `deploy.sh` manages Compose, and `test_vss.sh` runs offline checks. |
| `docker/` | Compose base and overlays for modes, vector databases, inference, UI, metrics and MCP. |
| `config/` | Runtime config; `config/nginx/` holds gateway routing (`nginx.conf`, `dual_ui.conf`, `singleton_ui.conf`). |
| `pipeline-manager/` | NestJS/TypeScript orchestrator + `/manager` API. |
| `search-ms/` | Python (Poetry, `^3.11`) video-search microservice. |
| `video-ingestion/` | Python ingestion service. |
| `mcp/` | MCP tool server exposing VSS search and summary to AI agents; runs with every VSS deployment (`docker/compose.mcp.yaml`). `mcp/compose.yaml` is a dev-only stack with MCP Inspector. |
| `cli/` | Go (`go 1.26`) summarizer CLI. |
| `ui/react/` | React front-end(s). |
| `chart/` | Helm chart for Kubernetes deployment. |
| `docs/` | User/developer documentation. |
| `ov_models/`, `data/`, `scripts/` | Model assets, sample/runtime data, helper scripts. |

## Tech Stack

NestJS + TypeScript (pipeline-manager), Python 3.11 + Poetry (search-ms,
video-ingestion, mcp), Go 1.26 (cli), React (ui), Docker Compose for local
deploy and Helm for Kubernetes. Inference via vLLM or OpenVINO Model Server.

## Conventions

- Run VSS commands from the **application root** (`sample-applications/video-search-and-summarization/`) unless a skill says otherwise.
- Every new source/config/doc file carries the SPDX header used across the repo
  (`SPDX-FileCopyrightText: (C) 2026 Intel Corporation` / `Apache-2.0`).
- Use `make <target>`; do not source `.env` or deployment scripts.
- Target the nginx gateway port (`12345`) and the `/manager/...` prefix; do not
  hit internal service ports directly.

## Skills

Reusable VSS workflow skills live under [`.github/skills/`](skills/). Use
[`.github/skills/skill-catalog.json`](skills/skill-catalog.json) to pick the
relevant skill, then read that skill's `SKILL.md`.

| User intent | Skill |
|---|---|
| Compose a vision app from capabilities + hardware, then deploy/verify (optionally with an agent) | `vss-create-vision-app` |
| Deploy, start, stop, dry-run, or clean VSS | `vss-deploy` |
| Check health, detect running mode, or debug containers | `vss-troubleshoot` |
| Build or push VSS Docker images | `vss-build` |
| Summarize videos through Pipeline Manager | `vss-summarize-video` |
| Upload, index, or search videos (text or image) | `vss-search-index` |
| Run, debug (MCP Inspector) or extend the MCP server | `vss-mcp-integration` |
| Call the VSS API from code or tests | `vss-api-client` |
| Verify a deployment end to end (smoke test) | `vss-e2e-smoke` |
| Tune chunking, frames, audio, or concurrency | `vss-pipeline-config` |
| Live metrics, traces, or pipeline bottlenecks | `vss-observability` |
| Change DLStreamer/EVAM ingestion pipelines | `vss-dlstreamer-pipeline` |
| Add a NestJS module to Pipeline Manager | `vss-add-nest-module` |
| Pick a VLM for Intel Core Ultra / Arc | `vlm-model-selector` |

## Skill Loading Rules

- Load only the skill needed for the current request.
- Use a skill's `references/` files only when its `SKILL.md` points to them.
- Prefer the repo's real interfaces: `Makefile`, `scripts/deploy.sh`, Docker Compose,
  and the Pipeline Manager API at `/manager/...`.
- Run commands yourself when the harness permits it and relay the result.
- Probe `GET /manager/health` before API workflows. If the backend is not
  healthy, use `vss-troubleshoot` or `vss-deploy`.

## Path Conventions

All paths in the skill catalog are relative to the VSS application root. The skills
live in `.github/skills` as the shared location for Codex, Copilot CLI, Claude
Code, Cursor, and local agent scripts.
