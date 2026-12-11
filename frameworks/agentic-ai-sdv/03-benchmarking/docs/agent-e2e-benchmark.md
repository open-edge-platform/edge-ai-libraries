> **DEMO ONLY — NOT FOR PRODUCTION USE.** These materials are for
> demonstration/evaluation only; use synthetic data in isolated test environments,
> and do not connect to live business/payment systems or use real sensitive data.

# Agent E2E benchmark (Tier 2)

Tier 2 measures **wall-clock time from user prompt to final agent response** through the [Hermes Agent](https://github.com/nousresearch/hermes-agent) **gateway HTTP API** (`POST /v1/chat/completions` on port **3001** by default). It is separate from Tier 1 vLLM inference benchmarks in [`bench/run_all.py`](../bench/run_all.py).

## Quickstart

```bash
cd /path/to/frameworks.ai.agentic-ai-sdv/03-benchmarking
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

cp agent_bench.yaml.example agent_bench.yaml
# edit prompts / matrix in agent_bench.yaml

# Gateway down — validate config only:
./run_agent_bench.sh --config agent_bench.yaml --dry-run
./run_agent_bench.sh --config agent_bench.yaml --list-scenarios

# When Hermes is up:
export BENCH_AGENT_API_KEY="your-shared-secret"   # match ~/.hermes/.env
./run_agent_bench.sh --config agent_bench.yaml
```

Outputs: `agent_results.json`, `agent_report.md`, and (by default) per-run text under `runs/agent/<timestamp>/` — `*.assistant.txt` plus matching `*.prompt.txt` for you to review (not auto-scored). Set `BENCH_AGENT_SAVE_RESPONSE=0` to skip saving text.

## Why a run can take a long time

1. **One HTTP request = whole agent job.** A single matrix cell is one gateway call that may include many LLM turns and tool calls until Hermes closes the stream.
2. **Matrix multiplies wall time.** `n_images: [1,2]` × `cpu_threads: [1,4]` = **4 sequential runs**, each up to `timeout_sec`, plus `cooldown_sec` between them.
3. **Heavy agent tasks.** OCR and code-repair scenarios invoke **tesseract / shell / git** via Hermes tools; allow enough `timeout_sec` and start with `smoke_ping`.
4. **Wrong API key** can behave differently than a fast 401 on streaming endpoints — always set `BENCH_AGENT_API_KEY` to match `API_SERVER_KEY` in `~/.hermes/.env`.

**Start with:** `./run_agent_bench.sh --config agent_bench.yaml.example --scenario smoke_ping` (~5s).

**Sock-read cap:** `BENCH_AGENT_SOCK_READ_SEC` (default **120**) aborts if the SSE stream goes silent that long, even when Hermes is still “working” offline.


| Flag | Purpose |
|------|---------|
| `--config PATH` | Scenario YAML (default `agent_bench.yaml`) |
| `--scenario ID` | Run one scenario (repeatable) |
| `--list-scenarios` | Print enabled scenario ids |
| `--dry-run` | Validate fixtures and print resolved prompts (no HTTP) |
| `--preflight-only` | `GET /health` and `/v1/models`; exit 2 if gateway down |

If the gateway is unreachable on a full run, the harness writes results with `status: gateway_unavailable`, marks matrix rows as `skipped`, and exits **2**.

## Environment

| Variable | Default | Meaning |
|----------|---------|---------|
| `BENCH_AGENT_GATEWAY_URL` | `http://127.0.0.1:3001/v1` | Hermes API base |
| `BENCH_AGENT_API_KEY` | Required; no default | Operator-provided Hermes `API_SERVER_KEY`; sent as a bearer token |
| `BENCH_AGENT_MODEL` | _(empty)_ | Optional model id in payload |
| `BENCH_AGENT_TIMEOUT` | `900` | Per-request timeout (seconds) |
| `BENCH_AGENT_COOLDOWN_SEC` | `10` | Pause between matrix runs |
| `BENCH_AGENT_REPS` | `1` | Default reps if not set in YAML |
| `BENCH_AGENT_WRITE_ON_PREFLIGHT_FAIL` | `1` | Write JSON on failed preflight |
| `BENCH_AGENT_SAVE_RESPONSE` | `1` | Write `*.assistant.txt` / `*.prompt.txt` under `runs/agent/<timestamp>/` |
| `BENCH_AGENT_RESPONSE_DIR` | `runs/agent` | Root directory for response artifact folders (under `03-benchmarking/`) |

## Configurable scenarios

Edit `agent_bench.yaml` (see [`agent_bench.yaml.example`](../agent_bench.yaml.example)):

- **`scenarios[]`**: each case has `id`, `messages` (inline or `file:`), `fixtures`, and `matrix` sweep axes.
- **Placeholders** in prompts: `{image_dir}`, `{n_images}`, `{cpu_threads}`, `{image_paths_inline}`, `{repo_path}`, `{workspace_dir}`, `{run_id}`, etc.
- **Add a case**: copy a scenario block, point `fixtures` at new assets, adjust prompts — no Python change required.

Optional **`include:`** list at the top of YAML merges additional scenario files.

Long prompts can live under [`agent_scenarios/`](../agent_scenarios/).

## Prerequisites (Hermes + vLLM)

1. vLLM serving with tool calling and ≥64k context (see [02-local-inferencing README](../../02-local-inferencing/README.md)).
2. Hermes gateway with API server on `127.0.0.1:3001` (`API_SERVER_HOST=127.0.0.1`, matching API key).
3. MCP tools for each scenario:
    - OCR: server under `fixtures/ocr/mcp-server/` (implement/register it in
       `~/.hermes/config.yaml`).
    - Video analysis: server under `fixtures/video/mcp-server/`, registered by
       `./register-video-mcp-server.sh` from `03-benchmarking/` (see
       `fixtures/video/mcp-server/README.md`).

The harness **does not** start or stop Hermes or vLLM.

## Built-in scenarios

| Id | Purpose | Fixtures |
|----|---------|----------|
| `ocr_batch` | Tesseract OCR on `{image_dir}` | `fixtures/ocr/images/` |
| `code_repair` | Local bugfix + tests | `fixtures/code_repair/small/` (template) → `runs/code_repair/small/` (per-run repo) |
| `task_video_analysis` | Video narrative + VLM benchmark metrics through MCP | `fixtures/video/lion_480p.mp4` + `fixtures/video/mcp-server/` |
| `csv_report` | Filter/aggregate a synthetic city CSV → Markdown report | `fixtures/tier2/csv_report/` (template) → `runs/tier2/csv_report/` (per-run workspace) |
| `rename_refactor` | Rename a function across four Python modules and all references | `fixtures/tier2/rename_refactor/` (template) → `runs/tier2/rename_refactor/` (per-run workspace) |
| `meeting_ics` | Book a meeting by writing an iCalendar file | none (empty) → `runs/tier2/meeting_ics/` (per-run workspace) |
| `pdf_summary` | Explain a PDF research paper to a six-year-old (needs `pdftotext`) | `fixtures/tier2/pdf_summary/` (template) → `runs/tier2/pdf_summary/` (per-run workspace) |
| `commit_message` | Write a Conventional Commit message for a unified diff | `fixtures/tier2/commit_message/` (template) → `runs/tier2/commit_message/` (per-run workspace) |

### Running all scenarios, or just one

All scenarios live in the single config [`agent_bench.yaml.example`](../agent_bench.yaml.example).
Since `--scenario` is only a filter, omitting it runs every enabled scenario sequentially
(each self-seeding via its own `setup:` hook) into a single aggregated `agent_report.md` /
`agent_results.json`. Passing `--scenario <id>` (repeatable) runs one or a subset.

```bash
# everything in one shot
./run_agent_bench.sh --config agent_bench.yaml.example
# one case (repeatable for a subset)
./run_agent_bench.sh --config agent_bench.yaml.example --scenario code_repair
```

### Per-case results table

`agent_report.md` opens with a **Results by case** table so every scenario shows the two
key aspects at a glance:

| Column | Meaning |
|--------|---------|
| Status | `Pass` if every run for the scenario completed within `timeout_sec` with no error, else `Failed`. This is **execution status**, not task correctness — output is judged by manual review. |
| Time taken | Median end-to-end latency across the scenario's runs (seconds). |

The detailed per-run **Run log** and **E2E latency by scenario** tables follow for drill-down.

### `code_repair` auto-reset

`code_repair` is self-resetting — no manual cleanup between runs. A per-scenario
`setup:` hook runs [`fixtures/code_repair/reset_repo.sh`](../fixtures/code_repair/reset_repo.sh)
before every run, which:

1. copies the pristine template `fixtures/code_repair/<repo_profile>/` (plain
   source with the seeded bug, no `.git`) into a throwaway working repo under
   `runs/code_repair/<repo_profile>/` (`runs/` is already git-ignored), and
2. `git init`s it and commits the buggy code on branch `main`.

The agent is prompted to create its fix on a **new branch** off `main` (never
committing to `main`, no remote/PR). Because the working repo is rebuilt from
scratch each run, `main` always holds the identical failing state and fix
branches never leak between runs.

The generic `setup:` hook (a `command` list or shell string, optional `cwd`,
with `{repo_path}` / `{repo_profile}` / `{cpu_threads}` / `{workspace_dir}`
placeholders) works for any scenario; `code_repair` and the Tier 2 file
scenarios use it by default. Override its timeout with `BENCH_AGENT_SETUP_TIMEOUT`
(default 120s).

### Tier 2 file scenarios

Five file-based scenarios with original fixtures live in the same
[`agent_bench.yaml.example`](../agent_bench.yaml.example) config as the core scenarios.
Each uses a `setup:` hook running
[`fixtures/tier2/seed_workspace.sh`](../fixtures/tier2/seed_workspace.sh) to
rebuild a fresh per-run workspace from a pristine `workspace_template`, exposed to the
prompt as `{workspace_dir}`:

- `fixtures.workspace_template` — pristine seed dir (e.g. `fixtures/tier2/<id>/`)
- `fixtures.workspace_dir` — throwaway per-run workspace (e.g. `runs/tier2/<id>/`, git-ignored)

```bash
./run_agent_bench.sh --config agent_bench.yaml.example --scenario csv_report
./run_agent_bench.sh --config agent_bench.yaml.example --scenario rename_refactor
./run_agent_bench.sh --config agent_bench.yaml.example --scenario meeting_ics
./run_agent_bench.sh --config agent_bench.yaml.example --scenario pdf_summary
./run_agent_bench.sh --config agent_bench.yaml.example --scenario commit_message
```

The harness reports execution status only; check task quality afterwards:

| Scenario | Asset | Output | How to check |
|----------|-------|--------|--------------|
| `csv_report` | `cities.csv` (synthetic, from [`gen_cities_csv.py`](../fixtures/tier2/gen_cities_csv.py)) | `city_report.md` | compare with `python3 fixtures/tier2/gen_cities_csv.py --answers` |
| `rename_refactor` | `telemetry.py`, `dashboard.py`, `trip_log.py`, `alerts.py` | in-place rename `parse_can_frame` → `decode_can_frame` | `python3 grade_rename_refactor.py runs/tier2/rename_refactor` (syntax, leftovers, references, no unrelated edits, unchanged behaviour) |
| `meeting_ics` | none (empty workspace) | `*.ics` | `python3 grade_meeting_ics.py runs/tier2/meeting_ics` ("next Thursday" resolved from the .ics mtime; override with `--today YYYY-MM-DD`) |
| `pdf_summary` | `attention_is_all_you_need.pdf` (third-party arXiv paper, see [`NOTICE.md`](../fixtures/tier2/NOTICE.md)) | `kid_summary.txt` | manual review (length, simple language, banned jargon) |
| `commit_message` | `change.diff` (OTA download retry change) | `commit_message.txt` | manual, with the [review rubric](commit-message-rubric.md) (not shown to the agent) |

Both graders exit `0` when every check passes and `1` otherwise.

`pdf_summary` needs **`pdftotext`** on the Hermes host to extract the PDF text
(a host prerequisite, like `tesseract` for `ocr_batch`); if it is missing the agent may
fall back to installing a PDF library at run time, adding cross-machine variance.

`cities.csv` is regenerated deterministically with
`python3 fixtures/tier2/gen_cities_csv.py`; re-run it only if you change the generator.

Add another task by placing its seed files under `fixtures/tier2/<id>/`, adding a
prompt under `agent_scenarios/tier2/`, and appending a scenario block to
`agent_bench.yaml.example` — no code change.

## Layout

```
bench/agent_config.py    # env defaults
bench/agent_client.py    # Hermes streaming client
bench/agent_tasks.py     # YAML + templating
bench/agent_run.py       # CLI orchestrator
bench/agent_report.py    # agent_report.md
agent_bench.yaml.example
agent_scenarios/
fixtures/
run_agent_bench.sh
```
