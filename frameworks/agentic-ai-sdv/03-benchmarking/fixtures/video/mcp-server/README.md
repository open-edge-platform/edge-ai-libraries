# Video analysis MCP server

Stdio MCP server for the Tier 2 `task_video_analysis` benchmark. It exposes one
tool, `analyze_video`, which extracts frames from a video, sends them to the
configured vision model, and returns a narrative description plus benchmark
metrics.

`run_agent_bench.sh` automatically runs the registrar for the
`task_video_analysis` scenario. To run the setup manually, register it in
`~/.hermes/config.yaml` and restart the Hermes gateway:

```bash
cd /data/frameworks.ai.agentic-ai-sdv/03-benchmarking
./register-video-mcp-server.sh
hermes gateway stop
hermes gateway run
```

The script follows the same contract as the EdgeMart MCP registrar: exit `0`
means config changed and the gateway should be restarted; exit `3` means the
server was already registered and up to date. Use `--dry-run` to preview.

It writes/reconciles an entry equivalent to:

```yaml
mcp_servers:
  video-analysis-benchmark:
    enabled: true
    command: python3
    args:
      - /data/frameworks.ai.agentic-ai-sdv/03-benchmarking/fixtures/video/mcp-server/server.py
    env:
      BENCH_BASE_URL: http://localhost:8000/v1
      BENCH_MODEL: Qwen3.6-35B-A3B
```

The inference server must accept requests without authentication; the registrar
does not forward API keys. Frame extraction needs `ffmpeg`/`ffprobe` on `PATH`, or OpenCV
available to the Python interpreter used by Hermes.

Smoke-test the stdio server without Hermes:

```bash
cd /data/frameworks.ai.agentic-ai-sdv/03-benchmarking
printf '%s\n%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}' \
  | python3 fixtures/video/mcp-server/server.py
```

Run the agent benchmark:

```bash
cd /data/frameworks.ai.agentic-ai-sdv/03-benchmarking
./run_agent_bench.sh --config agent_bench_video.yaml.example --scenario task_video_analysis
```