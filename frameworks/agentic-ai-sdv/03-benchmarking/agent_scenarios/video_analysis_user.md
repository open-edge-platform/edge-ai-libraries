Use the `analyze_video` MCP tool to analyze this video:

{video_path}

Call the tool with these arguments:

- `video_path`: `{video_path}`
- `frames`: `{frames}`
- `width`: `{width}`
- `max_tokens`: `{max_tokens}`

Return the result in two short sections:

1. `Narrative`: one paragraph describing the video as a continuous scene.
2. `Benchmark`: include TTFT, decode time, E2E latency, prompt tokens, completion tokens, decode throughput, output throughput, frame extraction time, payload size, and realtime factor from the tool result.

Do not perform video analysis yourself. Use the MCP tool result.