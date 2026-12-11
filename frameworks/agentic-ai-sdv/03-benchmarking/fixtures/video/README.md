> **DEMO ONLY — NOT FOR PRODUCTION USE.** These materials are for
> demonstration/evaluation only; use synthetic data in isolated test environments,
> and do not connect to live business/payment systems or use real sensitive data.

# Video analysis benchmark

Samples frames from a video and times a vision-language model's description of it
against any OpenAI-compatible `/v1/chat/completions` endpoint (vLLM, OVMS, Hermes).

Frames are extracted locally and embedded as base64 `image_url` parts — the server
never needs filesystem access to the video.

## Layout

| File | Purpose |
|------|---------|
| `run.sh` | One-shot runner (defaults to `lion_480p.mp4`) |
| `video_bench.py` | CLI: extract frames, call the model, report latency/throughput |
| `frames.py` | Frame sampling (ffmpeg if present, OpenCV fallback) + base64 encoding |
| `generate_video.py` | Synthetic fixture clip generator (OpenCV) |
| `clips/` | Video fixtures (git-ignored output of `generate_video.py`) |

## Requirements

Python 3.9+ and stdlib only for the HTTP path. Frame extraction needs **either**
`ffmpeg`/`ffprobe` on `PATH` **or**:

```bash
pip install -r requirements.txt
```

`generate_video.py` always needs OpenCV.

## Quick start

```bash
cd 03-benchmarking/fixtures/video
./run.sh          # analyses lion_480p.mp4 against localhost:8000
```

Or from the repo root:

```bash
./benchmark.sh video
./benchmark.sh video --frames 16      # extra args pass through
```

Override without editing the script:

```bash
VIDEO=/path/to/clip.mp4 FRAMES=16 RUNS=5 \
  BENCH_MODEL=Qwen3.6-35B-A3B BENCH_BASE_URL=http://localhost:8000/v1 ./run.sh
```

Any extra arguments are passed through to `video_bench.py` (e.g. `./run.sh --prompt "Count the animals"`).

## Agent benchmark via MCP

For Tier 2, Hermes should call the video analysis as an MCP tool instead of this
CLI directly. `run_agent_bench.sh` automatically registers the video MCP server
for this scenario and restarts Hermes when the MCP config changes.

Manual setup is still available:

```bash
./register-video-mcp-server.sh
hermes gateway stop
hermes gateway run
```

```bash
./run_agent_bench.sh --config agent_bench_video.yaml.example --scenario task_video_analysis
```

## Manual invocation

```bash
python3 generate_video.py                       # writes clips/warehouse_line.mp4

python3 video_bench.py \
  --video clips/warehouse_line.mp4 \
  --base-url http://localhost:8000/v1 \
  --model Qwen3.6-35B-A3B \
  --frames 8 --max-tokens 512 --runs 3 \
  --json results.json --print-response
```

Point `--video` at a directory to benchmark every clip in it.

## Key options

| Flag | Default | Notes |
|------|---------|-------|
| `--frames` | `8` | Evenly spaced samples per video; drives prompt size |
| `--width` | `640` | Frames are downscaled to this width before encoding |
| `--detail` | `auto` | `low`/`high` hint passed through in `image_url` |
| `--max-tokens` | `512` | Generation budget |
| `--runs` | `1` | Repeats per video; results are aggregated |
| `--no-stream` | off | Blocking request; TTFT is not measured |
| `--disable-thinking` | off | Sends `chat_template_kwargs.enable_thinking=false` (Qwen-style) |
| `--use-proxy` | off | Env proxies are bypassed by default for local endpoints |
| `--frame-dir` | — | Persist extracted frames for inspection |
| `--timeout` | `600` | Per-request seconds |

Endpoint defaults come from `BENCH_BASE_URL` / `BENCH_MODEL`. The video CLI and
MCP server target local inference endpoints without authentication. They do not
read `BENCH_API_KEY` / `OPENAI_API_KEY` or send bearer tokens. This does not change
the separate Hermes agent benchmark, which still requires its operator-provided key.

## Prompting

A system message pins the model to answer-only output, and the user prompt asks for
a single narrative paragraph under 150 words — otherwise reasoning models emit a
per-frame outline that inflates `completion_tokens` and hits `max_tokens`.

Override with `--system` / `--prompt`, drop the system turn with `--no-system`, and
add `--disable-thinking` if the server still returns a reasoning preamble.

## Metrics

Printed per video as a `median / mean / p90 / min / max` table and written in full by `--json`:

| Metric | Meaning |
|--------|---------|
| `ttft_ms` | Time to first token — dominated by multimodal prefill of the frames |
| `ttft_ms_per_frame` | Prefill cost normalised by frame count |
| `decode_ms` | Generation time after the first token |
| `e2e_ms` | Full request latency |
| `prefill_tps` | `prompt_tokens / TTFT` |
| `decode_tps` | `completion_tokens / decode_ms` — generation speed without prefill |
| `output_tps` | `completion_tokens / e2e_ms` — end-user throughput |
| `prompt_tokens`, `prompt_tokens_per_frame` | Vision token cost of the frame set |
| `completion_tokens` | Generated length |

Per-video context also reported: video duration, frame count/width, `frames_per_video_sec`,
`frame_extract_ms` (local decode cost), `request_mib` (payload size), `truncated`
(runs that hit `max_tokens`), `wall_ms_median` (extract + inference) and
`realtime_factor` (video seconds analysed per wall-clock second).

Raise `--max-tokens` if `truncated` is non-zero — truncated runs make `e2e_ms` a
function of the token cap rather than the model.

`--json` includes each run's text response, so decode quality can be diffed across
models or frame counts.

## Sweeping frame counts

```bash
for n in 4 8 16; do
  python3 video_bench.py --video clips/warehouse_line.mp4 \
    --frames "$n" --runs 3 --json "results_f${n}.json"
done
```

## Equivalent raw request

The benchmark issues the multimodal form of this call:

```bash
curl -s http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "Qwen3.6-35B-A3B",
    "messages": [{"role":"user","content":[
      {"type":"text","text":"What is happening in this video?"},
      {"type":"image_url","image_url":{"url":"data:image/jpeg;base64,..."}}
    ]}],
    "max_tokens": 512,
    "temperature": 0
  }'
```
