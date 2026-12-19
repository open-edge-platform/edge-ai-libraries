# Audio Analyzer Microservice

This repository provides a FastAPI-based microservice for audio transcription
and optional voice-sentiment analysis. It accepts an uploaded audio file,
chunks it with FFmpeg, runs ASR on each chunk, and returns either a single
transcription response, an OpenAI-compatible Server-Sent Events stream, or a
streaming NDJSON event stream. It also exposes an OpenAI Realtime-shaped
WebSocket endpoint (`/v1/realtime`) for continuous, live audio streaming,
where server-side voice activity detection segments the feed into utterances.
When sentiment is enabled, it also returns a session-level sentiment summary.

Below, you'll find links to detailed documentation to help you get started,
configure, and deploy the microservice.

## Documentation

- Overview

  - [Overview](./docs/user-guide/index.md): A high-level introduction to the
    microservice and its capabilities.
  - [How It Works](./docs/user-guide/how-it-works.md): Internal request flow and the main
    components of the service.

- Getting Started

  - [Get Started](./docs/user-guide/get-started.md): Step-by-step entry point that walks
    you through your first run.
  - [System Requirements](./docs/user-guide/get-started/system-requirements.md): Hardware, OS, and
    runtime prerequisites.
  - [Run in Docker](./docs/user-guide/get-started/run-container.md): Step-by-step guide to running
    the microservice in a container.
  - [Run on the Host](./docs/user-guide/get-started/run-standalone.md): Step-by-step guide to
    running the microservice directly on the host.

- Deployment

  - [Build From Source](./docs/user-guide/get-started/build-from-source.md): Instructions for
    building the microservice from source.
  - [Configuration](./docs/user-guide/get-started/configuration.md): Instructions for changing the
    microservice configuration.

- API Reference

  - [API Reference](./docs/user-guide/api-reference.md): Comprehensive reference for the
    available REST API endpoints.
  - [Prometheus metrics](./docs/user-guide/api-reference.md#get-metrics): Optional
    direct scraping of transcription performance and request outcomes.

- Support

  - [Troubleshooting](./docs/user-guide/troubleshooting.md): Common issues and how to
    resolve them.

- Release Notes

  - [Release Notes](./docs/user-guide/release-notes.md): Notable updates, improvements,
    and known limitations.

## Notes

- Do not use this page as the run guide; use the linked docs above.
- The service exposes `X-Session-ID`; clients should read it if they want
  multi-upload sessions.
