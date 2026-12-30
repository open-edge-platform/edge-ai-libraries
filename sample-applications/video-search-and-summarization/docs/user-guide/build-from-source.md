<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# How to Build from Source

This section shows how to build the Video Search and Summary sample application from source.

> [!NOTE]
>
> - The dependent microservices can be built separately from their respective microservice folders which is recommended. There is an option provided to build dependencies along with sample application if required.
> - The build instruction is applicable only on an Ubuntu system.

## Prerequisites

1. Address all [prerequisites](./get-started.md#prerequisites).
2. Configure the required [environment variables](./get-started.md#set-required-environment-variables).
3. If the setup is behind a proxy, ensure `http_proxy`, `https_proxy`, and `no_proxy` are properly set on the shell.
4. Ensure `make` is installed on the system.

## Steps to Build from Source

1. **Clone the Repository**:

   Clone the Video Summary Sample Application repository:

   ```bash
   # Clone the latest on mainline
   git clone https://github.com/open-edge-platform/edge-ai-libraries.git edge-ai-libraries
   # Alternatively, Clone a specific release branch
   git clone https://github.com/open-edge-platform/edge-ai-libraries.git edge-ai-libraries -b <release-tag>
   ```

2. **Navigate to the Directory**:

   Go to VSS sample application directory:

   ```bash
   cd edge-ai-libraries/sample-applications/video-search-and-summarization
   ```

3. **Build the Docker Images**:

   If you need to customize the application or build your own images, you can use the `make build` command in the repository.

   **3.1 Customizing Build Configuration**

   The Makefile constructs image names from registry URL, project name, and tag.
   Build options follow the same precedence: Make arguments, exported environment,
   non-empty values in `ENV_FILE` (default `.env`), then defaults.
   `make build ENV_FILE=build.env` reads `NO_CACHE`, `ADD_COPYLEFT_SOURCES`,
   `http_proxy`, `https_proxy`, and `no_proxy` from that file. For `make build-deps`,
   the embedding image uses the same flags. Upstream build scripts support their
   own options; the vector retriever also receives `--copyleft` when enabled.

     ```bash
     make init-env
     make list
     ```

   The generated `.env` uses `intel/` and `latest`, for example `intel/pipeline-manager:latest`.
   `PROJECT_NAME` adds a registry namespace. For example,
   `make list REGISTRY_URL=registry.example.com PROJECT_NAME=team TAG=dev` shows
   `registry.example.com/team/pipeline-manager:dev`. `REGISTRY` overrides the
   entire prefix. Use `REGISTRY=` for bare local tags and repeat the same
   settings when deploying. `make list` shows names, not whether images exist.

   **3.2 Building Images**

   The Makefile provides targets to build and push images. Use make commands to build the dependent microservices and application microservices.

   `make build` builds five application images: `pipeline-manager`, `vss-ui`,
   `video-search`, `video-ingestion`, and `vss-mcp-server`. `make build-deps`
   builds [Multimodal Embedding Serving](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/multimodal-embedding-serving/index.html),
   [Multimodal Data Preparation](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/multimodal-data-preparation/index.html),
   and both [Vector Retriever](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/vector-retriever/index.html)
   images (`vector-retriever-vdms` and `vector-retriever-milvus`).

   ```bash

   # Build the application images
   make build

   # Optional: rebuild dependencies from source
   make build-deps

   # Push all built images to the configured registry
   make push
   ```

   After building, you can verify the created images with:

   ```bash
   docker image ls
   ```

4. **Run the Application**:

   Building from source only produces the images. To run and access the
   application, follow the deployment steps in the
   [Get Started](./get-started.md) guide.

## Scanning Built Images

Run `make trivy-scan-image SCAN_BUILD_DEPS=true` to build and scan the
application and dependency images, including both vector-retriever backends.
Without `SCAN_BUILD_DEPS=true`, the scan includes dependency images only if
they are already available locally.

## Building with Copyleft Sources

If you need to include copyleft sources in your build, you can set the following environment variable:

```bash
export ADD_COPYLEFT_SOURCES=true
```

When this environment variable is set to `true`, it allows the Dockerfiles to conditionally include copyleft sources when needed.

## Troubleshooting

- If you encounter any issues during the build or run process, check the Docker logs for errors:

  ```bash
  docker logs <container-id>
  ```
