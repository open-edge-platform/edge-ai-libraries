<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Video Search and Summarization

Use the Video Search and Summarization (VSS) sample application to search through your videos, summarize them, and more.

This foundational sample application provides four deployment modes:

| Mode | Setup Command | Usage | Capability |
|---|---|---|---|
| 📝 Summary | `source setup.sh --summary` | Create concise summaries of long-form videos or live streams, automatically. | Combine insights from different data types using Generative AI Vision Language Models (VLMs), computer vision, and audio analysis. |
| 🔍 Search | `source setup.sh --search` | Find specific content within large video datasets, or across live RTSP cameras, through natural language. | Extract and index visual, audio, and textual features from video frames using multimodal embedding models. Continuously index live RTSP camera streams. Query using natural language. |
| 🔀 Dual UI | `source setup.sh --summary --search` | Run summarization and search side-by-side with separate UIs. | Both summary and search capabilities with independent UI instances. |
| 🔗 Unified UI | `source setup.sh --summary-and-search` | Create summaries of videos and search for specific content in a single unified UI. | Search over video summary's text embeddings for more relevant results. |

## See It in Action

**Summarize a video**: upload a video, pick a preset, and get a summary built from per-chunk captions, object detection, and the audio transcript.

![Summarizing a store aisle video in the VSS UI](./docs/user-guide/_assets/vss-summary.gif)

**Search your videos**: index videos, then describe a moment in natural language to get ranked clips with detections.

![Indexing two street videos and searching them in natural language in the VSS UI](./docs/user-guide/_assets/vss-search.gif)

<sub>Sample videos: `store-aisle-detection.mp4` from [intel-iot-devkit/sample-videos](https://github.com/intel-iot-devkit/sample-videos) (CC-BY-4.0), and `people.mp4` and `Coco Walking in Berkeley.mp4` from the [OpenVINO Notebooks sample data](https://storage.openvinotoolkit.org/repositories/openvino_notebooks/data/data/video/). Waiting time for processing is sped up.</sub>

## Why Use VSS?

- **Data privacy**: Local processing ensures your data stays private.
- **Ease of use**: You can search using natural language.
- **Improved accuracy**: Multi-modal analysis works on video, audio, and text at the same time, which improves the results.
- **Scalability**: You can work on one or multiple videos automatically.

The detailed documentation to help you get started, configure, and deploy the sample application along with the required microservices are as follows.

## Documentation

- **Get Started**
  - [Get Started](./docs/user-guide/get-started.md): How to get started with the sample application.
  - [System Requirements](./docs/user-guide/get-started/system-requirements.md): What hardware and software you need to run the sample application.

- **Deployment**
  - [How to Build from Source](./docs/user-guide/build-from-source.md): How to build from source code.
  - [How to Deploy with Helm](./docs/user-guide/deploy-with-helm.md): How to deploy using the Helm chart.

- **Features**
  - [Geo Spatial Map View](./docs/user-guide/geo-spatial-map-view.md): Show search results as pins on a map.

- **AI Agent Integration**
  - [Agentic Video Analytics](./docs/user-guide/agentic-video-analytics.md): Use AI agents such as Claude Code, OpenClaw, and Hermes Agent with the VSS MCP server to review incidents, find people, track them across cameras, and get customized summaries.
  - [Build Visual AI Agents with VSS](./docs/user-guide/visual-ai-agents.md): Build a visual AI agent: install Hermes with a model on OpenVINO Model Server, and connect it to the VSS MCP server on one Intel host.
  - [MCP Server](./docs/user-guide/mcp-server.md): Connect AI agents to VSS Search using the Model Context Protocol (MCP).
  - [Agent Skills](./AGENTS.md): Discover reusable VSS workflow skills for Codex, Copilot CLI, Claude Code, and other coding agents.

- **API Reference**
  - [API Reference](./docs/user-guide/api-reference.md): Comprehensive reference for the available REST API endpoints.

- **Release Notes**
  - [Release Notes](./docs/user-guide/release-notes.md): Information on the latest updates, improvements, and bug fixes.
