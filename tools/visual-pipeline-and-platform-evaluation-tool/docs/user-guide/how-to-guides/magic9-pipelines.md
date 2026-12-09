# Running Magic 9 Video Analytics Pipelines

This guide explains how to set up and run the three Magic 9 end-to-end (E2E) Video Analytics pipelines
(light, medium, and heavy) in ViPPET. All pipeline settings come from the
[edge-workloads-and-benchmarks](https://github.com/open-edge-platform/edge-workloads-and-benchmarks) repository:
the [pipeline architecture description](https://github.com/open-edge-platform/edge-workloads-and-benchmarks/blob/main/docs/PIPELINE.md),
the [pipeline_constructor.sh](https://github.com/open-edge-platform/edge-workloads-and-benchmarks/blob/main/workloads/edge-ai-pipelines/pipeline-utils/pipeline_constructor.sh)
script, the
[model-conversion README](https://github.com/open-edge-platform/edge-workloads-and-benchmarks/blob/main/tools/model-conversion/README.md),
and the
[media-downloader README](https://github.com/open-edge-platform/edge-workloads-and-benchmarks/blob/main/tools/media-downloader/README.md).

## Introduction

The Magic 9 Video Analytics pipelines are a set of edge AI benchmark workloads built with GStreamer and
Deep Learning Streamer (DL Streamer). Each pipeline decodes an H.265 video, detects objects, tracks them,
and classifies the detected objects. The three configurations represent three tiers of AI complexity:

- **Light** - one lightweight detection model and one classification model.
- **Medium** - a medium detection model and two classification models.
- **Heavy** - a larger detection model and two classification models.

Running all three on the same platform shows how throughput scales with model complexity.

## Prerequisites

### Models

The pipelines use five INT8 OpenVINO™ models:

| Model Name   | Task           | Dimensions     | Dataset  |
|--------------|----------------|----------------|----------|
| YOLOv11n     | Detection      | 640x640 (INT8) | COCO     |
| YOLOv11m     | Detection      | 640x640 (INT8) | COCO     |
| YOLOv5m      | Detection      | 640x640 (INT8) | COCO     |
| ResNet-50    | Classification | 224x224 (INT8) | ImageNet |
| MobileNet-V2 | Classification | 224x224 (INT8) | ImageNet |

You can install the detection models directly in ViPPET, or convert all five models with the benchmark repository
and upload them. Use the models from the benchmark repository if you want to compare your results with the
published benchmark results.

#### Install the Detection Models in ViPPET

- **YOLOv11n** - On the Models page, select **YOLO 11n 640x640** and click **Install**. The model is installed in
  INT8 precision in `/models/output/ultralytics/public/yolo11n/INT8/yolo11n.xml`. It is quantized with a different
  calibration dataset (`coco128`) than the model from the benchmark repository (COCO 2017).
- **YOLOv11m** and **YOLOv5m** - On the Models page, click **Add New Model**, open the **Ultralytics Model** tab,
  search for `yolo11m` or `yolov5m`, and click **Install**. Models from this tab are installed without INT8
  quantization:
  - YOLOv11m is installed in FP32 and FP16 precision, for example in
    `/models/output/ultralytics/public/yolo11m/FP16/yolo11m.xml`.
  - YOLOv5m is installed in FP32 precision in `/models/output/ultralytics/public/yolov5m/FP32/yolov5m.xml`.

Models that are not in INT8 precision change the inference load, so the results are not directly comparable with
the published benchmark results.

ResNet-50 and MobileNet-V2 in INT8 precision are not available for installation in ViPPET. Convert them with the
benchmark repository and upload them, as described below.

#### Convert and Upload the Models from the Benchmark Repository

Convert and quantize the models with the tools in the
[model-conversion](https://github.com/open-edge-platform/edge-workloads-and-benchmarks/blob/main/tools/model-conversion/README.md)
directory of the benchmark repository. The converted models are saved in the `collateral/models/` directory.

Upload each INT8 model on the Models page as a `.zip` archive, as described in
[Uploading Custom Models](../user-guide/model-management.md#uploading-custom-models). The archive must contain
the `model.xml` and `model.bin` files at its root, so rename the converted files before you pack them, for example
`yolo11n.xml` to `model.xml` and `yolo11n.bin` to `model.bin`.

Uploaded models are stored in `/models/output/custom_uploaded_models/geti/openvino/<model name>/FP16/model.xml`.
Spaces in the model name are replaced with underscores. The `geti/openvino/FP16` part of the path is a default
set by the upload service and does not reflect the model precision.

#### Model Paths in the Launch Strings

Replace the relative model paths used in the launch strings below with the paths of the models installed or
uploaded in ViPPET.

The `model-proc` JSON files referenced by the pipelines (`resnet-50.json`, `mobilenet-v2.json`, and `yolo-v5.json`)
must also be reachable from the ViPPET backend container. Use the full path to each file in the launch strings.

### Videos

Download and transcode the videos with the
[media-downloader](https://github.com/open-edge-platform/edge-workloads-and-benchmarks/blob/main/tools/media-downloader/README.md)
tool of the benchmark repository. The videos are saved in the `collateral/media/hevc/` directory:

- `bears_1080.h265` - used by the light and heavy pipelines (2 objects per frame).
- `apple_1080.h265` - used by the medium pipeline (1 object per frame).

Both files are H.265 1080p30 videos transcoded from 4K source videos.

Upload both files on the Videos page, as described in [Videos](../user-guide/input-management/videos.md).
Uploaded videos are available in `/videos/input/uploaded/`. The `.h265` extension and the `h265` codec are accepted
by default.

## Pipeline Configurations

The configurations come from the
[pipeline architecture description](https://github.com/open-edge-platform/edge-workloads-and-benchmarks/blob/main/docs/PIPELINE.md)
of the benchmark repository:

| Config | Video                         | Detection               | Classification                          |
|--------|-------------------------------|-------------------------|-----------------------------------------|
| light  | bears_1080.h265 (2 obj/frame) | YOLOv11n (640x640) INT8 | ResNet-50 (224x224) INT8                |
| medium | apple_1080.h265 (1 obj/frame) | YOLOv5m (640x640) INT8  | ResNet-50 + MobileNet-V2 (224x224) INT8 |
| heavy  | bears_1080.h265 (2 obj/frame) | YOLOv11m (640x640) INT8 | ResNet-50 + MobileNet-V2 (224x224) INT8 |

All launch strings in this guide are for the GPU. For CPU and NPU, see
[Device Configuration Reference](#device-configuration-reference).

## Light AI Pipeline

The light pipeline detects objects with YOLOv11n and classifies them with ResNet-50.

Pipeline structure:

```text
filesrc location=bears_1080.h265 ! parsebin ! decodebin3
 ! queue
 ! gvadetect model=detection/yolov11n_640x640/INT8/yolo11n.xml device=GPU pre-process-backend=va-surface-sharing nireq=2 ie-config=NUM_STREAMS=2 batch-size=8 inference-interval=3 threshold=0.5 model-instance-id=yolov11n
 ! queue
 ! gvatrack tracking-type=1 config=tracking_per_class=false
 ! queue
 ! gvaclassify model=classification/resnet-v1-50-tf/INT8/resnet-v1-50-tf.xml model-proc=classification/resnet-v1-50-tf/resnet-50.json device=GPU pre-process-backend=va-surface-sharing nireq=2 ie-config=NUM_STREAMS=2 batch-size=8 inference-interval=3 inference-region=1 model-instance-id=resnet50
 ! queue
 ! gvafpscounter starting-frame=2000
 ! fakesink sync=false async=false
```

ViPPET replaces `decodebin3` with a parser and a decoder that match the inference device, for example a VA-API
decoder with `video/x-raw(memory:VAMemory)` output for the GPU. You do not have to select the decoder manually.

### Option A: Use a Pipeline Template

1. Open the **Pipelines** tab and click **Create Pipeline**.
1. Enter a name, a description, and tags, for example `Magic 9 Light`.
1. Select the detection and classification template (D-T-C).
1. Select `bears_1080.h265` as the source file, YOLOv11n as the detection model, and ResNet-50 as the classification
   model.
1. Create the pipeline, open it in the Pipeline Builder, and set the `device` property of the detection and
   classification elements to `GPU`.
1. Adjust the remaining element properties to the values from the launch string above (see
   [Key GStreamer Element Parameters](#key-gstreamer-element-parameters)).
1. Click **Run Pipeline**.

For details about the creation form, see [Creating New Pipelines](../user-guide/pipeline-management/pipeline-configuration.md).

### Option B: Paste the Launch String

1. Open the **Pipelines** tab and click **Create Pipeline**.
1. Switch to the **From Description** tab.
1. Enter a name, a description, and tags.
1. Paste the launch string from above into the **Pipeline Description** field. Replace the file, model, and
   `model-proc` paths with the paths available in your ViPPET installation (for example
   `/videos/input/uploaded/bears_1080.h265`).
1. Click **Create**, and then run the pipeline from the Pipeline Builder.

For details, see [Creating pipelines from GST description string](../user-guide/pipeline-management/pipeline-configuration.md#creating-pipelines-from-gst-description-string)
and [Configuring and Running Pipelines](../user-guide/pipeline-management/pipeline-execution.md).

### Key GStreamer Element Parameters

- `device` - Device that runs the inference: `CPU`, `GPU`, or `NPU`.
- `pre-process-backend` - Backend used to prepare frames for inference. `va-surface-sharing` keeps decoded frames in
  GPU memory and avoids copies to system memory (GPU). `va` runs pre-processing with VA-API (NPU). `opencv` runs
  pre-processing in system memory (CPU).
- `batch-size` - Number of frames processed in a single inference request. Larger batches improve throughput at the
  cost of latency.
- `inference-interval` - Runs inference on every N-th frame. With `inference-interval=3`, objects between inferred
  frames are carried by the tracker.
- `nireq` - Number of parallel inference requests per model instance.
- `ie-config` - OpenVINO™ plugin configuration passed as `KEY=VALUE`. `NUM_STREAMS=2` sets the number of
  parallel inference streams on the GPU.
- `threshold` - Minimum confidence of the detections that are kept. The pipelines use `0.5`.
- `model-instance-id` - Streams that use the same ID share one model instance.
- `inference-region` - With `inference-region=1`, `gvaclassify` classifies each detected object (region of interest)
  instead of the whole frame.

## Medium AI Pipeline

The medium pipeline has the same structure as the light pipeline, with a different detection model and input video,
and an additional classification model.

```text
filesrc location=apple_1080.h265 ! parsebin ! decodebin3
 ! queue
 ! gvadetect model=detection/yolov5m_640x640/INT8/yolov5m-640_INT8.xml model-proc=detection/yolov5m_640x640/yolo-v5.json device=GPU pre-process-backend=va-surface-sharing nireq=2 ie-config=NUM_STREAMS=2 batch-size=8 inference-interval=3 threshold=0.5 model-instance-id=yolov5m
 ! queue
 ! gvatrack tracking-type=1 config=tracking_per_class=false
 ! queue
 ! gvaclassify model=classification/resnet-v1-50-tf/INT8/resnet-v1-50-tf.xml model-proc=classification/resnet-v1-50-tf/resnet-50.json device=GPU pre-process-backend=va-surface-sharing nireq=2 ie-config=NUM_STREAMS=2 batch-size=8 inference-interval=3 inference-region=1 model-instance-id=resnet50
 ! queue
 ! gvaclassify model=classification/mobilenet-v2-1.0-224-tf/INT8/mobilenet-v2-1.0-224.xml model-proc=classification/mobilenet-v2-1.0-224-tf/mobilenet-v2.json device=GPU pre-process-backend=va-surface-sharing nireq=2 ie-config=NUM_STREAMS=2 batch-size=8 inference-interval=3 inference-region=1 model-instance-id=mobilenetv2
 ! queue
 ! gvafpscounter starting-frame=2000
 ! fakesink sync=false async=false
```

Key differences from the light pipeline:

- Different detection model: YOLOv5m instead of YOLOv11n.
- Different input video: `apple_1080.h265` instead of `bears_1080.h265`.
- Additional classification model: MobileNet-V2, run after ResNet-50.
- YOLOv5m uses an explicit `model-proc` file (`yolo-v5.json`).

Create the pipeline with Option A or Option B from the [Light AI Pipeline](#light-ai-pipeline) section. With
Option A, the template provides only one classification stage, so Option B is the simpler way to create this
pipeline.

## Heavy AI Pipeline

The heavy pipeline has the same structure as the medium pipeline, with a larger detection model and a different
input video.

```text
filesrc location=bears_1080.h265 ! parsebin ! decodebin3
 ! queue
 ! gvadetect model=detection/yolov11m_640x640/INT8/yolo11m.xml device=GPU pre-process-backend=va-surface-sharing nireq=2 ie-config=NUM_STREAMS=2 batch-size=8 inference-interval=3 threshold=0.5 model-instance-id=yolov11m
 ! queue
 ! gvatrack tracking-type=1 config=tracking_per_class=false
 ! queue
 ! gvaclassify model=classification/resnet-v1-50-tf/INT8/resnet-v1-50-tf.xml model-proc=classification/resnet-v1-50-tf/resnet-50.json device=GPU pre-process-backend=va-surface-sharing nireq=2 ie-config=NUM_STREAMS=2 batch-size=8 inference-interval=3 inference-region=1 model-instance-id=resnet50
 ! queue
 ! gvaclassify model=classification/mobilenet-v2-1.0-224-tf/INT8/mobilenet-v2-1.0-224.xml model-proc=classification/mobilenet-v2-1.0-224-tf/mobilenet-v2.json device=GPU pre-process-backend=va-surface-sharing nireq=2 ie-config=NUM_STREAMS=2 batch-size=8 inference-interval=3 inference-region=1 model-instance-id=mobilenetv2
 ! queue
 ! gvafpscounter starting-frame=2000
 ! fakesink sync=false async=false
```

Key differences from the medium pipeline:

- Different detection model: YOLOv11m instead of YOLOv5m.
- Different input video: `bears_1080.h265` instead of `apple_1080.h265`.

## Device Configuration Reference

The launch strings above target the GPU. The following table lists the inference properties for each device:

| Device | `pre-process-backend` | `nireq` / `ie-config`                | `batch-size` |
|--------|-----------------------|--------------------------------------|--------------|
| CPU    | `opencv`              | Not set                              | `8`          |
| GPU    | `va-surface-sharing`  | `nireq=2`, `ie-config=NUM_STREAMS=2` | `8`          |
| NPU    | `va`                  | `nireq=4`                            | `1` (forced) |

To run a pipeline on another device, change these properties in every `gvadetect` and `gvaclassify` element:

- **CPU**:
  1. Set `device=CPU`.
  1. Set `pre-process-backend=opencv`.
  1. Remove `nireq=2` and `ie-config=NUM_STREAMS=2`.
- **NPU**:
  1. Set `device=NPU`.
  1. Set `pre-process-backend=va`.
  1. Change `nireq=2` to `nireq=4`.
  1. Remove `ie-config=NUM_STREAMS=2`.
  1. Set `batch-size=1`.

The benchmark repository also defines pipelines that split the work across devices, for example detection on the
GPU and classification on the NPU. In such a pipeline, set the properties of each element according to the device
that runs it.
