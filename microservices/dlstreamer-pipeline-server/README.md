# Deep Learning Streamer Pipeline Server <a name="deep-learning-streamer-pipeline-server"></a>

## Contents

- [Contents](#contents)
  - [Deep Learning Streamer Pipeline Server](#deep-learning-streamer-pipeline-server)
    - [Overview](#overview)
    - [Architecture](#architecture)
  - [Security Considerations](#security-considerations)
  - [Prerequisites For Target System](#prerequisites-for-target-system)
  - [Quick try out](#quick-try-out)
      - [Pull the docker image and start container](#pull-the-image-and-start-container)
      - [Run default sample](#run-default-sample)
  - [Build from source](#build-from-source)
      - [Prerequisites](#prerequisites)
      - [Build Deep Learning Streamer Pipeline Server Image and start container](#build-deep-learning-streamer-pipeline-server-image-and-start-container)
      - [Run default sample](#run-default-sample-1)
  - [Learn More](#learn-more)

## Overview

Deep Learning Streamer Pipeline Server (DL Streamer Pipeline Server) is a Python-based, interoperable containerized microservice for easy development and deployment of video analytics pipelines. It is built on top of [GStreamer](https://gstreamer.freedesktop.org/documentation/) and [Deep Learning Streamer (DL Streamer)](https://github.com/open-edge-platform/dlstreamer/blob/v2026.3.0/docs/user-guide/index.md), providing video ingestion and deep learning inferencing functionalities.

Video analytics involves the conversion of video streams into valuable insights through the application of video processing, inference, and analytics operations. It finds applications in various business sectors including healthcare, retail, entertainment, and industrial domains. The algorithms utilized in video analytics are responsible for performing tasks such as object detection, classification, identification, counting, and tracking on the input video stream.

> [!NOTE]
> Detailed documentation for Deep Learning Streamer Pipeline Server can be found on
> [the documentation website](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/dlstreamer-pipeline-server/index.html).

## Architecture

![Deep Learning Streamer Pipeline Server Architecture](./docs/user-guide/_assets/dls-pipelineserver-simplified-arch.png)

## Security Considerations

By design, DL Streamer Pipeline Server ships with two defaults that deployers must
be aware of:

- **No built-in authentication on the REST API.** `/pipelines/*` and `/models`
  endpoints (port `8080`) accept requests from any network peer that can reach
  them. Restricting access (firewall rules, network policy, or an authenticating
  reverse proxy/API gateway) is the responsibility of the deploying
  infrastructure, not this microservice. Do not expose this port to an untrusted
  network without such a layer in front of it.
- **HTTPS/mTLS is disabled by default** (`HTTPS=false`, `MTLS_VERIFICATION=false`).
  TLS termination is expected to be provided by deployment infrastructure (e.g. an
  ingress/gateway) unless you explicitly set `HTTPS=true` — see
  [environment-variables.md](./docs/user-guide/get-started/environment-variables.md)
  and the [HTTPS how-to guide](./docs/user-guide/advanced-guide/detailed_usage/how-to-advanced/https/dlstreamer_pipeline_server_https.md).
- **`source`/`destination` file paths are restricted to `/home/pipeline-server/resources`
  inside the container.** Any `file://` URI or file-type destination path
  (`destination.metadata.path`) outside that directory is rejected, to prevent a
  client from reading/writing arbitrary files on the container filesystem. If you
  previously mounted your own video/image/model folder at a different container
  path, remount it under `/home/pipeline-server/resources` instead (e.g.
  `- /your/host/folder:/home/pipeline-server/resources/your-folder` in
  `docker-compose.yml`) and update any `file://` references in your requests to
  match the new container path.

## Prerequisites For Target System

- [System Requirements](./docs/user-guide/get-started/system-requirements.md)

## Quick try out

Follow the steps in this section to quickly pull the latest pre-built Deep Learning Streamer Pipeline Server docker image followed by running a sample usecase.

### Pull the image and start container

- Clone the repository and change to the docker directory inside DL Streamer Pipeline Server project:

  ```sh
    git clone https://github.com/open-edge-platform/edge-ai-libraries.git -b release-2026.3.0
    cd edge-ai-libraries/microservices/dlstreamer-pipeline-server/docker
  ```

- Pull the image with the latest tag from registry:

   ```sh
     # Update DLSTREAMER_PIPELINE_SERVER_IMAGE in <path/to/dlstreamer-pipeline-server/docker/.env> if necessary
     docker pull "$(grep ^DLSTREAMER_PIPELINE_SERVER_IMAGE= .env | cut -d= -f2-)"
   ```

- Run the image with the [compose file](./docker/docker-compose.yml) provided in this repo:

   ```sh
     docker compose up
   ```

### Run default sample

Once the container is up, we will send a pipeline request to Deep Learning Streamer Pipeline Server to run a detection model on a warehouse video. Both the model and video are provided as default sample in the docker image.

We will send the below curl request to run the inference.
It comprises of a source file path which is `warehouse.avi`, a destination, with metadata directed to a json fine in `/tmp/resuts.jsonl` and frames streamed over RTSP with id `pallet-defect-detection`. Additionally, we will also provide the GETi model path that would be used for detecting defective boxes on the video file.

Open another terminal and send the following curl request:

``` sh
    curl http://localhost:8080/pipelines/user_defined_pipelines/pallet_defect_detection -X POST -H 'Content-Type: application/json' -d '{
    "source": {
        "uri": "file:///home/pipeline-server/resources/videos/warehouse.avi",
        "type": "uri"
    },
    "destination": {
        "metadata": {
            "type": "file",
            "path": "/tmp/results.jsonl",
            "format": "json-lines"
        },
        "frame": {
            "type": "rtsp",
            "path": "pallet-defect-detection"
        }
    },
    "parameters": {
        "detection-properties": {
            "model": "/home/pipeline-server/resources/models/geti/pallet_defect_detection/deployment/Detection/model/model.xml",
            "device": "CPU"
        }
    }
}'
```

> [!NOTE]
> Frame destinations support `overlay` and optional `overlay-properties`.
>
> - If `"overlay": true`, frames are streamed with `gvawatermark` applied.
> - If `"overlay": false`, frames are streamed without `gvawatermark`, and `frame.overlay-properties` is ignored.
> - If your pipeline in [config.json](configs/default/config.json) already includes custom `gvawatermark` settings (for example, `displ-cfg=show-roi=...` or `displ-cfg=hide-roi=...`), set `"overlay": false` to avoid applying a second default watermark.
> - `frame.overlay-properties` accepts any `gvawatermark` options supported by DL Streamer.
>
> Example with overlay disabled:
>
> ```json
> "frame": {
>     "type": "rtsp",
>     "path": "pallet-defect-detection",
>     "overlay": false
> }
> ```
>
> Example RTSP frame destination with `overlay-properties`:
>
> ```json
> "frame": {
>     "type": "rtsp",
>     "path": "pallet-defect-detection",
>     "overlay": true,
>     "overlay-properties": {
>         "font-scale": 1.5,
>         "draw-txt-bg": false,
>         "thickness": 3
>     }
> }
> ```

The REST request will return a pipeline instance ID, which can be used as an identifier to query later the pipeline status or stop the pipeline instance. For example, a6d67224eacc11ec9f360242c0a86003.

- To view the metadata, open another terminal and run the following command:

  ```sh
    tail -f /tmp/results.jsonl
  ```

- RTSP Stream will be accessible at `rtsp://<SYSTEM_IP_ADDRESS>:8554/pallet-defect-detection`.  Users can view this on any media player e.g. vlc (as a network stream), ffplay etc

  ![sample frame RTSP stream](./docs/user-guide/_assets/sample-pallet-defect-detection.png)

To check the pipeline status and stop the pipeline send the following requests:

- view the pipeline status that you triggered in the above step:

   ```sh
    curl --location -X GET http://localhost:8080/pipelines/status
   ```

- stop a running pipeline instance:

   ```sh
    curl --location -X DELETE http://localhost:8080/pipelines/{instance_id}
   ```

Now you have successfully run the Deep Learning Streamer Pipeline Server container, sent a curl request to start a pipeline within the microservice which runs the Geti based pallet defect detection model on a sample warehouse video. Then, you have also looked into the status of the pipeline to see if everything worked as expected and eventually stopped the pipeline as well.

---

## Build from source

You can build either an optimized or an extended DL Streamer Pipeline Server image (for Ubuntu22, Ubuntu24 and Ubuntu26) based on your use case. The extended image contains the OpenVINO Model API and ROS2 on top of the optimized image. The Geti SDK has not been included in DLSPS images since the 2026.3 release. Its upstream repository is archived and deprecated, is no longer maintained, supports Geti v2.x but not v3.0+, and reports known security issues. Geti-specific model download and inference features are therefore unavailable in these images.

> [!NOTE]
> Ensure to set the right values in the [.env file](./docker/.env) for building
> DL Streamer Pipeline Server optimized image > and DL Streamer Pipeline Server
> extended image when you follow the below steps. The mentioned file has the
> necessary details written as comments.

### Prerequisites

Add the following lines in [.env file](./docker/.env) if you are behind a proxy.

  ``` sh
  http_proxy= # example: http_proxy=http://proxy.example.com:891
  https_proxy= # example: https_proxy=http://proxy.example.com:891
  no_proxy= # example: no_proxy=localhost,127.0.0.1
  ```

Update the following lines in [.env file](./docker/.env) for choosing the right base and target images and also for naming the image that gets built.

  ``` sh
  # See .env file for example values
  BASE_IMAGE=

  # See .env file for example values
  DLSTREAMER_PIPELINE_SERVER_IMAGE=

  # See .env file for example values
  BUILD_TARGET=
  ```

  > [!NOTE]
  > If you do not have access to the above mentioned `BASE_IMAGE`, then you can build [DL Streamer docker image from source](https://github.com/open-edge-platform/dlstreamer/blob/v2026.3.0/docs/user-guide/dev_guide/advanced_install/advanced_build_docker_image.md) and use it as `BASE_IMAGE` in the above mentioned `.env` file

### Build Deep Learning Streamer Pipeline Server image and start container <a name="build-image-and-start-container"></a>

Run the following commands:

To enable GPU/NPU you must first grant the container user access to GPU/NPU device(s).Because Docker Compose does not evaluate shell expressions, you need to determine the `render` group ID on the host system and define/export it as an environment variable **before** running Docker Compose. You can add group ID in `[WORKDIR]/edge-ai-libraries/microservices/dlstreamer-pipeline-server/docker/.env`
To check the render ID group you can use below command:

  ```sh
  stat -c "%g" /dev/dri/render* | head -1
  ```

  ```sh
  cd docker
  source .env # sometimes this is needed as docker compose doesn't always pick up the necessary env variables
  docker compose build
  ```

   The docker image of DL Streamer Pipeline Server is now built (based on the .env changes done above) and available for you to run.

  ```sh
  docker compose up
  ```

---

### Run default sample

Refer to the relevant [Get Started](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/dlstreamer-pipeline-server/get-started.html#run-default-sample) section to run default sample upon bringing up Intel® Deep Learning Streamer Pipeline Server container.

---

## Legal compliance: Build a docker image containing sources for GPL/LGPL/AGPL binary distributed components

  ```sh
    docker build -f sources.Dockerfile -t intel/dlstreamer-pipeline-server:2025.3.0-sources .
  ```

  Run the following command to view the directory structure of source code for distributed GPL/LGPL/AGPL components:

  ```sh
    docker run intel/dlstreamer-pipeline-server:2025.3.0-sources
  ```

---

## Troubleshooting

- [Troubleshooting](./docs/user-guide/troubleshooting.md)

---

## Learn More

- Understand the components, services, architecture, and data flow, in the [Overview](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/dlstreamer-pipeline-server/index.html)
- For more details on advanced configuration, usage of features refer to [Advanced User Guide](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/dlstreamer-pipeline-server/advanced-guide.html).
- For more tutorials refer [here](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/dlstreamer-pipeline-server/get-started.html)
