---
name: vss-deploy
description: Deploys and manages VSS through Makefile targets (scripts/deploy.sh + Docker Compose overlays). Use this skill for local lifecycle tasks such as configuration, startup, mode changes, inspection, shutdown, data cleanup, and health checks. It supports summary, search, dual, and unified modes with GPU and vLLM variants.
license: Apache-2.0
metadata:
  version: "3.0.0"
  tags: "vss deployment operational"
---

<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# VSS Deploy

Deploy, switch, inspect, and tear down VSS with `Makefile` (`scripts/deploy.sh` + `scripts/env.sh`). Use this skill only
for `sample-applications/video-search-and-summarization`. Ground every answer in
the repository files - especially `Makefile`, `scripts/deploy.sh`, `scripts/env.sh`, and `docker/compose.*.yaml` - and do
not invent flags, services, ports, or variables. **Run the commands yourself and
relay the output;** do not hand the deploy command to the user.

## Answer contract when the host is not reachable

The user may be planning ahead, or Docker / the VSS source may be unavailable
here. In that case **do not stall and do not invent output.** Answer with the
exact command sequence instead: the bootstrap step, the config/secrets step, the
Make target with its overrides, the health wait, and the resulting URLs -
plus which command the user must run themselves and why. State plainly that the
commands were not executed. Never end the answer by asking whether to run them.

## Mandatory bootstrap and credential contract

Every deployment answer must run or, after a host blocker, show and report this
exact setup shape:

```bash
SKILL_DIR=".github/skills/vss-deploy"
APP_ROOT="$(bash "$SKILL_DIR/scripts/vss-bootstrap.sh")"
cd "$APP_ROOT"
export VSS_CREDENTIALS_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/vss/vss.credentials"
./.github/skills/vss-deploy/scripts/gen-secrets.sh
source .github/skills/vss-deploy/vss.config
source "$VSS_CREDENTIALS_FILE"
```

Report the resolved `APP_ROOT`, whether it was reused without cloning, and the
bootstrap's no-hit fallback (shallow `--depth 1`, single-branch, sparse checkout
of only the VSS app from `main`). The canonical files are `vss.config` and the
external `$VSS_CREDENTIALS_FILE`; do **not** substitute stale filenames such as
`vss.config.env`, `vss.secrets.env`, or an in-checkout credentials file.

Before any real deploy, config render, stop, or model-download path, run a
bounded Docker host preflight such as `docker info >/dev/null 2>&1`. If it fails,
stop immediately: do not deploy, do not wait for model download, and
do not retry a missing daemon. Report the observed host blocker and provide the
exact deferred Make commands required by the answer contract.

## Environment setup (run first)

This skill drives the Video Search & Summarization app through its real source
files, so the VSS application must be present and you must run commands from its
app root. **Do this before anything else**, and it works whether or not the VSS
source is already in your workspace.

Run the bundled bootstrap. It resolves the app root in this order and prints it
as the only line on stdout:

1. **Walk up from the current directory** looking for a VSS app root - a
   directory carrying all three markers `Makefile`, `docker/`, and
   `pipeline-manager/`.
2. **Ask git for the enclosing repository** (`git rev-parse --show-toplevel`) and
   check whether it holds `sample-applications/video-search-and-summarization`,
   or is itself a VSS app root. This is what makes your own clone - or a fork -
   work unchanged.
3. **Reuse a checkout a previous bootstrap already placed** in
   `${XDG_CACHE_HOME:-$HOME/.cache}/vss-src/edge-ai-libraries`.

If any of those hit, that checkout is **reused and NO clone is performed**. Only
when all three miss does it clone - and then only a **shallow (`--depth 1`),
single-branch, sparse** checkout of just
`sample-applications/video-search-and-summarization` from `main`:

```bash
# SKILL_DIR is THIS skill's own directory (shown to you when the skill loads);
# in-repo it is .github/skills/vss-deploy. Works the same if the skill is installed standalone.
SKILL_DIR=".github/skills/vss-deploy"
APP_ROOT="$(bash "$SKILL_DIR/scripts/vss-bootstrap.sh")"
cd "$APP_ROOT"
```

Every command below assumes the working directory is this `APP_ROOT`. To pull
from a fork/branch or reuse a specific checkout dir, override `VSS_REPO_URL`,
`VSS_REPO_BRANCH`, or `VSS_CLONE_DIR` before running it. The bootstrap refuses
to overwrite an existing non-VSS clone destination.

## Mode routing

| User says | Make target | Config dry-run | UI URL |
|---|---|---|---|
| "summary" / "summarize videos" / "summary only" | `make deploy-summary` | `make config-summary` | `http://<host-ip>:12345/` |
| "search" / "search my videos" / "search only" | `make deploy-search` | `make config-search` | `http://<host-ip>:12345/` |
| "both" / "dual" / "side by side" / "two UIs" | `make deploy-dual` | `make config-dual` | `…/summary/` and `…/search/` |
| "unified" / "one UI" / "search over summaries" / "all" | `make deploy-unified` | `make config-unified` | `http://<host-ip>:12345/` |

If the user is ambiguous, ask which mode; do **not** default silently.

If the user wants to index **live RTSP cameras**, route to `make deploy-search` or
`make deploy-dual`. Live ingestion is deliberately off in `make deploy-summary` (no dataprep) and
in `make deploy-unified` (text-only embedding model, which cannot embed video frames).
See [references/modes-and-overlays.md](references/modes-and-overlays.md) for the
`UI_LIVE_STREAMS_FEATURE` / `LIVE_STREAM_ENABLED` / `LIVE_RETENTION_HOURS` /
`LIVE_STREAM_MAX_CONCURRENT` knobs.

## Quick deployment flow

1. Work from the application root resolved by the bootstrap:

   ```bash
   cd "$APP_ROOT"
   ```

2. **Provide models + credentials.** `.env.example` intentionally leaves all
   model variables (`VLM_MODEL_NAME`, `OD_MODEL_NAME`, `ASR_MODEL`,
   `MULTIMODAL_EMBEDDING_MODEL`, `TEXT_EMBEDDING_MODEL`,
   `DATAPREP_DETECTION_MODEL`) blank so users/skills choose them explicitly.
   This skill provides ready-to-use model defaults in committed
   [`vss.config`](./vss.config), and generates credentials outside the checkout
   via [`scripts/gen-secrets.sh`](./scripts/gen-secrets.sh) (or `make init-env`
   auto-generates random hex credentials into owner-only `0600` `.env`).

   Precedence is strictly: `Make CLI args > exported shell env > non-empty ENV_FILE (.env) > defaults`.

   ```bash
   export VSS_CREDENTIALS_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/vss/vss.credentials"
   ./.github/skills/vss-deploy/scripts/gen-secrets.sh     # creates it if absent
   source .github/skills/vss-deploy/vss.config            # exports required model IDs
   source "$VSS_CREDENTIALS_FILE"                         # exports service credentials
   ```

3. **Dry-run first when unsure** - render the resolved Compose configuration
   without starting containers. Do not publish raw output: it can contain
   credentials. A preview skips required model and credential checks.

   ```bash
   make config-summary >/dev/null     # or config-search / config-dual / config-unified
   ```

4. **Deploy - run it yourself.** Make runs `scripts/deploy.sh` in a clean
   subprocess (no script sourcing required). First stop any prior stack so a
   different mode cannot collide, then deploy:

   ```bash
   make stop               # before switching modes on an existing deployment
   make deploy-summary     # or deploy-search / deploy-dual / deploy-unified
   ```

   **Run this in the background** (`run_in_background: true`) or with a long
   timeout. Before Compose starts, `scripts/deploy.sh` launches a transient
   `<project>-vss-model-download` container on loopback port `8640` when the selected OD
   artifact or an OVMS VLM/split LLM artifact is missing.

5. **Wait for health, inspect status/logs, and print URLs:**

   ```bash
   make health-check HEALTH_TIMEOUT=300
   make status
   # make logs SERVICE=pipeline-manager   # optional live log follow
   ```

## Config-only inspection

```bash
make config-summary
make config-search
make config-dual
make config-unified
```

## Choose OVMS, vLLM, CPU, or GPU

Default summarization backend is OVMS (`ovms-service`, profile `ovms`) from
`docker/compose.summary.yaml`. Pass overrides directly as Make CLI arguments
(Tier 1 precedence) or exported shell variables (Tier 2):

```bash
make deploy-summary                                                       # OVMS CPU default
make deploy-summary VLM_TARGET_DEVICE=GPU                                 # OVMS GPU; preconverted models keep their precision
make deploy-summary LLM_TARGET_DEVICE=GPU OVMS_LLM_MODEL_NAME=OpenVINO/Qwen3-4B-int8-ov
make deploy-summary ENABLE_VLLM=true VLM_MODEL_NAME=Qwen/Qwen3-VL-4B-Instruct
make deploy-summary ENABLE_VLLM_GPU=true VLM_MODEL_NAME=Qwen/Qwen3-VL-4B-Instruct
make deploy-search ENABLE_EMBEDDING_GPU=true                              # GPU for search embeddings
```

For vLLM, `scripts/deploy.sh` adds `docker/compose.vllm.yaml`, starts `vllm-cpu-service`
(profile `vllm`) on host port `8200`, and uses `VLM_MODEL_NAME` for both
captioning and final summary. Experimental `ENABLE_VLLM_GPU=true` instead adds
`docker/compose.vllm.xpu.yaml`, selects profile `vllm-xpu`, and disables OVMS.
For OVMS (no vLLM toggle), `scripts/deploy.sh` adds `docker/compose.ovms.yaml`, which
makes a healthy `ovms-service` a required dependency of `pipeline-manager`, so
startup fails instead of continuing without a model server.
For OVMS GPU, `scripts/deploy.sh` also adds
`docker/compose.gpu_ovms.yaml`, which mounts the GPU and NPU devices into
`ovms-service` (`openvino/model_server:2026.5.1`, one image for CPU, GPU and NPU).

Each Make target runs in a subprocess. Derived storage names do not persist
in the calling shell. Repeat overrides such as `APP_HOST_PORT=18080` on
subsequent targets or export them before running Make.

## Refresh cached images

Docker reuses a cached image for moving tags such as `latest`. Set
`PULL_ALWAYS=true` on the deployment target to run Compose
`up -d --pull always` and start the model-download container with
`--pull always`:

```bash
make deploy-summary PULL_ALWAYS=true
```

`PULL_ALWAYS` must be `true` or `false` and only applies to deployment.

## Lifecycle: bring down or reset

Stop and cleanup do not require models or credentials. Use the same `ENV_FILE`
and `COMPOSE_PROJECT_NAME` as deployment for lifecycle commands.

```bash
make stop       # stop/remove containers across VSS overlays/profiles
make clean-data # also remove VSS application data volumes
make help
```

`make clean-data` stops the stack and removes the selected project's
`minio_data`, `pg_data`, `vdms-db`, `milvus-db`, `milvus-etcd`, and `data-prep`
volumes when present. The default prefix is `vss_`; a custom project uses
`<project>_`. Model-cache volumes and the host-backed `ov_models/` are preserved.

## Default ports & URLs

`HOST_IP` is auto-detected by `scripts/deploy.sh`; `APP_HOST_PORT` defaults to `12345`.

| Surface | URL |
|---|---|
| UI (summary / search / unified) | `http://<HOST_IP>:<APP_HOST_PORT>/` |
| UI (dual mode) | `…/summary/` and `…/search/` |
| Pipeline Manager API + docs | `…/manager/docs`, health `…/manager/health` |
| Video Search docs (search modes) | `http://<HOST_IP>:7890/docs` |
| Data Prep docs (search modes) | `http://<HOST_IP>:6016/docs` |
| Embedding server docs (search modes) | `http://<HOST_IP>:9777/docs` |
| MCP server (all modes) | `http://<HOST_IP>:<APP_HOST_PORT>/mcp` (via the nginx gateway) |

## Troubleshooting ("why won't vss come up")

1. `ERROR: <VAR> is not set` → missing shell env var; re-source `vss.config`
   plus `$VSS_CREDENTIALS_FILE` (step 2).
2. `Invalid VECTORDB_BACKEND` → set `VECTORDB_BACKEND` to `vdms`
   or `milvus`.
3. Health never goes green → `make status`, then `make logs SERVICE=pipeline-manager`
   or select the relevant service, such as `ovms-service` or `vllm-cpu-service`.
4. Wrong/partial stack already running → `make stop` then redeploy.
5. Setup fails before Compose starts → inspect the reported
   `ov_models/model-download-*.log`; if loopback port `8640` is occupied, set
   `MODEL_DOWNLOAD_HOST_PORT` to a free port and rerun.

For anything past these basics - model-server crashes, OVMS token/cache/GPU
errors, host model-cache or model-download permission failures, search returning no results,
NPU/OpenGL issues - hand off to the installed `vss-troubleshoot` skill by name
and the canonical guide at `docs/user-guide/troubleshooting.md`.

## Final answer audit trail

Tool arguments may not be visible to the user or evaluator. The final answer
must therefore report the bootstrap result: resolved `APP_ROOT`, the change to
that directory, and whether an existing checkout was reused without cloning.
Also state that a total bootstrap miss falls back to a shallow (`--depth 1`),
single-branch, sparse checkout of only the VSS app from `main`.

Name every requested Make target and override, and distinguish commands that
completed from commands blocked by the host. For a blocked deployment, provide
the exact Make command, health endpoint, and resulting URL. For `make clean-data`, say that it performs the
stop/removal itself, list the affected user-data volumes, and explicitly state
that model-cache volumes and the host-backed `ov_models/` directory are
preserved.

## References

- Exact mode-to-overlay/profile/service/URL mapping:
  [`references/modes-and-overlays.md`](./references/modes-and-overlays.md).
- Required and optional environment variables:
  [`references/env-vars.md`](./references/env-vars.md).
