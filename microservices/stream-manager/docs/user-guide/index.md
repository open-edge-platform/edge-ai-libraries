<!-- SPDX-FileCopyrightText: (C) 2026 Intel Corporation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Stream Manager

<!--hide_directive
<div class="component_card_widget">
  <a class="icon_github" href="https://github.com/open-edge-platform/edge-ai-libraries/tree/main/microservices/stream-manager">
     GitHub
  </a>
  <a class="icon_document" href="https://github.com/open-edge-platform/edge-ai-libraries/blob/main/microservices/stream-manager/README.md">
     Readme
  </a>
</div>
hide_directive-->

Stream Manager is a video stream management microservice for the Open Edge Platform that
attaches RTSP video streams, keeps a rolling buffer of each stream, and records video on
request. The service also returns clips and frames from a recording for a given time range.

## Quick Start

**Prerequisites**:

- **Operating system**: Ubuntu 22.04 LTS or later (this guide was tested on Ubuntu 22.04.5 LTS).
- **Docker**: version 29.0 or later (this guide was tested on Docker 29.4.3).

**Quick start run**:

The simplest way to run Stream Manager is to pull and run its pre-built image:

```bash
docker run --rm -d --name stream-manager -p 49173:8080 \
  -v stream-manager-data:/data \
  intel/stream-manager:latest
```

Once the command succeeds, you can access the API status and documentation here:

Status: `http://localhost:49173/v1/status`

API docs: `http://localhost:49173/docs/v1/index.html`

To stop the application:

```bash
docker stop stream-manager
```

> [!NOTE]
> Port `49173` might already be in use on your machine. If so, `docker run` fails.
> Pick a free port. Replace `49173` in the command and the URLs above with it.

## Documentation

- [Get Started](./get-started.md
./cleanup.md): Run the application as a container.
- [Configuration](./get-started/configuration.md): All `config.json` settings and their defaults.
- [Recording Cleanup](./cleanup.md): Set recording expiry and cleanup schedules.
- [API Reference](./api-reference.md): All REST API endpoints.
- [Build From Source](./get-started/build-from-source.md): Build and run on a host or as a container image.

## Third-Party Sources

Stream Manager includes FFmpeg and other third-party libraries.
A separate source image is provided which contains source archives, license notices,
and build records. See [Third-Party Sources](./third-party-sources.md)
to learn how to access this source image and the bundled source code files.

<!--hide_directive
:::{toctree}
:hidden:

./get-started.md
./cleanup.md
./api-reference.md
./third-party-sources.md
Release Notes <./release-notes.md>

:::
hide_directive-->
