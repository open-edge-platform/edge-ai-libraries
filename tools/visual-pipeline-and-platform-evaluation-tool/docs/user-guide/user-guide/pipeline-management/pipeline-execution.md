<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Configuring and Running Pipelines

## Editing Pipeline Parameters

In the Pipeline Builder, you can view and configure the elements of the pipeline. For example, you can change
the *model* and *device* parameters in Object Detection and Object Classification elements.

![Edit Pipeline Properties](../../_assets/ViPPET-UI-Pipelines-Edit-Prop-light.png)

## Running Pipelines on CPU

You can run the pipeline and save the output video using CPU-based encoding. Once the pipeline starts,
CPU utilization should visibly increase. The generated output video is then available for inspection.

![Run Pipeline](../../_assets/ViPPET-UI-Pipelines-Run-light.png)

## Running Pipelines on GPU

You can run the pipeline on a GPU to evaluate potential performance improvements. This requires updating the device
settings in the detection and classification components. After configuring the pipeline, run it and record
the output. During execution, GPU utilization should visibly increase.

With output saving enabled, the pipeline might not achieve maximum performance. You can then rerun the pipeline
with output saving disabled to measure the impact of I/O overhead.

![Pipeline Builder Results](../../_assets/ViPPET-UI-PB-Results-light.png)

## Switching Variants

If you have multiple variants of the same pipeline, you can easily switch between them to compare
performance across different configurations.
To switch variants, select the desired variant from the dropdown menu next to the pipeline name.
This allows you to quickly evaluate how different models or hardware settings affect the pipeline's
performance without needing to create separate pipelines for each configuration.

![Switch Variant](../../_assets/ViPPET-UI-Pipelines-Variant-Switch-light.png)

## Media Decode Pipeline

The **Media Decode** pipeline measures video decoding without inference, scaling,
recording, or rendering. Each stream runs as a separate DLSPS 2.0 instance.
**Keep pipeline output** is off by default because encoding the output would limit
the measured decode throughput.

- **GPU** is the default when a supported Intel GPU is available. It uses
  `decodebin3` with `caps="video/x-raw(memory:VAMemory)"` to select the GPU media
  engine (VDBox). The DLSPS container needs access to a VA-capable render node.
- **CPU** uses the codec-matched CPU decoder and pins its streams to the detected
  E and LPE logical CPUs available to ViPPET. If none are available or the topology
  cannot be classified, ViPPET logs a warning and runs without variant pinning.
  Ensure that the same CPU IDs are available to the DLSPS container. The selected
  IDs are determined when ViPPET starts.

If GPU discovery fails during a run, ViPPET logs a warning and falls back to the
default decoder. Image sets and raw or Bayer camera inputs use their normal source
adaptation. If a compressed input's codec cannot be identified, the default decoder
is used and the CPU path is not guaranteed to use software decoding.

For compatibility, existing media-only graphs with CPU pinning and no `decodebin3`
caps still select VDBox. Explicit VA-memory caps select VDBox without pinning;
explicit `video/x-raw` caps select the normal codec-matched decoder.

### Hybrid CPU and VDBox Decode

To run CPU and VDBox decode streams side by side:

1. On the Performance page, select **Media Decode** with the **GPU** variant and
  set its number of streams.
1. Click **+ Add Pipeline**, select **Media Decode** with the **CPU** variant, and
  set its number of streams.
1. Click **Run performance test**.

Each stream of both variants runs as a separate DLSPS 2.0 instance. The results
report FPS for every stream, so CPU and VDBox decode throughput can be compared
in a single run. Actual capacity depends on the platform and workload; 66 GPU plus
101 CPU streams is an example target, not a guaranteed result. See
[Performance Testing](../benchmarking/performance-testing.md) for the remaining
test options.

### CPU Pinning in the Pipeline Definition

CPU pinning set with the core-pinning icon in the pipeline editor is saved with
the variant. Editing it requires advanced mode; saved pinning also applies to runs
started in simple mode. Through the API, set `cpu_pinning` alongside `nodes` and `edges` in
`pipeline_graph`; for predefined YAML variants, set it alongside
`pipeline_description`:

```yaml
- name: Decode
  cpu_pinning: [12, 13, 14, 15]
  pipeline_description: >-
    filesrc location=/videos/input/people.mp4 ! decodebin3 ! queue !
    gvafpscounter starting-frame=2000 !
    fakesink name=default_output_sink sync=false async=false
```

Core ids are hardware-specific; use the CPU topology from `GET /api/v1/devices`.
Every stream runs on all listed cores.
Variant pinning overrides test-level `pinned_cpu_cores` for that variant only.
Omitting the field when updating a variant preserves its pinning; sending an
empty list clears it.
