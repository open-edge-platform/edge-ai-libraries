# GenAI Use Case

This guide walks you through the **Video Captioning VLM** predefined pipeline. It uses the `gvagenai`
DL Streamer element together with a vision-language model (VLM) to generate concise, scene-level natural-language
captions from sampled frames of an input video. The captions are written as JSON Lines metadata by a dedicated
VLM branch, while a parallel video branch provides the output video or live preview with the captions shown next
to it.

## Step 1. Navigate to the predefined pipeline

1. Open the ViPPET UI and go to the **Pipelines** view from the left navigation.
1. Locate the **Video Captioning VLM** tile in the pipeline grid. It is identifiable by its
   **GenAi** tag badge shown on the card.
1. Click the tile (or one of its variant badges) to open it in the **Pipeline Builder**.

The pipeline ships with two variants — **CPU** and **GPU** — both pre-configured with the same
OpenVINO™ model. They differ only in the target inference device and in the corresponding pre-converted
OpenVINO™ model directory path used for that variant. Select the variant matching the hardware you want to benchmark.

> [!NOTE]
> `gvagenai` runs the model through OpenVINO™, which does not yet support vision-language models on
> NPU (only text and speech). NPU variants will be added if OpenVINO™ adds VLM-on-NPU support in the future.

## Step 2. Configure the GVAGenAI element

In the Pipeline Builder, click the **gvagenai** node to open its configuration panel.

![GenAI Properties](../../_assets/ViPPET-UI-GenAI-Props-light.png)

The following parameters are exposed in the UI (defaults shown reflect the predefined pipeline):

| Parameter             | Default                                   | Description                                                                                                                                                                                               |
| --------------------- | ----------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **model**             | `google/gemma-3-4b-it` (INT4)             | The vision-language model used for captioning. Only models on disk tagged for GenAI are listed. The on-disk path is resolved automatically from the selected variant (CPU/GPU).                           |
| **device**            | `CPU` / `GPU`                             | Target inference device. Set automatically by the selected variant; use the variant switcher to change devices rather than editing this field directly.                                                   |
| **prompt**            | `"Summarize this video in one sentence."` | Instruction sent to the VLM for each chunk of sampled frames. Edit it to control the style, length, or focus of the generated captions (for example, *"List the main activities visible in the scene."*). |
| **generation-config** | `max_new_tokens=64`                       | Generation-config controls for the VLM, expressed as a comma-separated `key=value` list (e.g., `max_new_tokens=128,temperature=0.7`). Larger values produce longer captions at the cost of latency.       |
| **frame-rate**        | `1`                                       | Number of frames per second sampled from the decoded video and fed to the VLM. Lower values reduce compute; higher values capture more temporal detail.                                                   |
| **chunk-size**        | `4`                                       | Number of sampled frames grouped into a single VLM inference call. One caption entry is emitted per chunk.                                                                                                |
| **metrics**           | `true`                                    | When `true`, the element adds generation metrics (token counts, TTFT, TPOT, generation time) to every answer. ViPPET uses them for the VLM metrics chart.                                                 |

The downstream `gvametapublish` and `gvafpscounter` nodes are
responsible for writing the JSON Lines output and reporting FPS, respectively.

> [!NOTE]
> The VLM branch of the Video Captioning VLM pipeline is *metadata-only*: it ends in an unnamed `fakesink`.
> The **Keep pipeline output** and **Enable live preview** options apply to the parallel video branch, which
> ends in `fakesink name=default_output_sink`.

## Step 3. Run the pipeline

1. Confirm that the input video is available under the shared `videos/input/` directory (the default pipeline
   uses `people.mp4`).
1. In **Pipeline options**, keep **Keep pipeline output** on, or turn on **Enable live preview**, to see the
   video with its captions. **Metadata JSON** is on by default for pipelines with `gvagenai`.
1. Click **Run pipeline**.
1. While the pipeline runs, the selected device's utilization (CPU/GPU/NPU) should increase visibly in the
   metrics charts.

## Step 4. Interpret the results

The test panel shows the results live while the pipeline runs and keeps them after it ends:

- **Video captions:** below the output video or live preview, a panel lists the VLM answers, newest first.
  Each entry shows the time of the answer, a **VLM** badge, the prompt and the generated caption.
- **Metadata JSON:** the records written by `gvametapublish`, one JSON object per VLM answer, streamed live
  from the job. Use the arrows to browse the records and **Follow** to jump to the newest one. The `metrics`
  block of an answer shows the main values (token counts, TTFT, TPOT, generation time, throughput); click
  the **...** button to expand it. With more than one stream, each stream has its own tab.
- **VLM Total Latency Over Time:** a chart, below the system metrics charts, of the time each VLM request
  takes to generate its answer. The tooltip also shows the time to first token (TTFT) and the time per
  output token (TPOT). The chart needs `metrics=true` on `gvagenai`; see
  [Pipeline Performance](../../developer-guide/metrics/pipeline-performance.md#vlm-generation-metrics) for
  how the values are collected.
- **Throughput (FPS):** the `gvafpscounter` element reports the steady-state processing rate after a short
  warm-up (the first 10 frames are skipped via `starting-frame=10`). It sits after `gvagenai`, so the FPS is
  the rate of the VLM branch, not of the video branch beside it.

![GenAI Results](../../_assets/ViPPET-UI-GenAI-Results-light.png)

To evaluate the pipeline across hardware, re-run it with a different variant selected and compare the
reported FPS, the VLM latency and the generated captions.

For VLM pipelines that raise alerts, see the [VLM Alerting Use Case](./vlm-alerting-use-case.md).
