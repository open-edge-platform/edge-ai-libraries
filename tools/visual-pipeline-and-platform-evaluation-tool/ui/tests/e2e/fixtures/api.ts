// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import type { Page, Route } from "@playwright/test";
import type {
  CpuCoreType,
  DefaultVideoDownloadResponse,
  DefaultVideoRecording,
  Device,
  Model,
  Node as GraphNode,
  Pipeline,
  PipelineGraph,
  Variant,
  VariantUpdate,
  Video,
} from "../../../src/api/api.generated";

const TIMESTAMP = "2026-01-01T00:00:00Z";

export type MockApiState = {
  pipelines: Pipeline[];
  devices: Device[];
  models: Model[];
  videos: Video[];
  defaultRecordings: DefaultVideoRecording[];
};

export const fulfillJson = (route: Route, body: unknown, status = 200) =>
  route.fulfill({
    status,
    contentType: "application/json",
    body: JSON.stringify(body),
  });

export const waitForVariantSave = (
  page: Page,
  pipelineId: string,
  variantId = "cpu",
) =>
  page.waitForRequest(
    (request) =>
      request.method() === "PATCH" &&
      request.url().endsWith(`/pipelines/${pipelineId}/variants/${variantId}`),
  );

/** `filesrc -> (extra nodes) -> fakesink` chain, the shape used by most predefined pipelines. */
export const linearGraph = (
  location: string,
  middle: Omit<GraphNode, "id">[] = [],
): PipelineGraph => {
  const nodes: GraphNode[] = [
    { id: "0", type: "filesrc", data: { location } },
    ...middle.map((node, index) => ({ ...node, id: String(index + 1) })),
    { id: String(middle.length + 1), type: "fakesink", data: {} },
  ];
  return {
    cpu_pinning: [],
    nodes,
    edges: nodes.slice(1).map((node, index) => ({
      id: `e${index}`,
      source: nodes[index].id,
      target: node.id,
    })),
  };
};

export const buildVariant = (
  overrides: Partial<Variant> & { pipeline_graph: PipelineGraph },
): Variant => ({
  id: "cpu",
  name: "CPU",
  read_only: false,
  media_only: false,
  pipeline_graph_simple: overrides.pipeline_graph,
  created_at: TIMESTAMP,
  modified_at: TIMESTAMP,
  ...overrides,
});

export const buildPipeline = (
  overrides: Partial<Pipeline> & { id: string; variants: Variant[] },
): Pipeline => ({
  name: overrides.id,
  description: `Pipeline ${overrides.id} used by e2e tests.`,
  source: "USER_CREATED",
  type: "vision",
  tags: [],
  created_at: TIMESTAMP,
  modified_at: TIMESTAMP,
  ...overrides,
});

export const buildCpuDevice = (
  cores: Array<{ cpu: number; core_type: CpuCoreType }> | null,
): Device => ({
  device_name: "CPU",
  full_device_name: "Intel(R) Core(TM) Ultra 7 165H",
  device_type: "INTEGRATED",
  device_family: "CPU",
  gpu_id: null,
  cpu_topology: cores
    ? {
        is_hybrid: new Set(cores.map((core) => core.core_type)).size > 1,
        source: "sysfs_pmu",
        cores: cores.map((core) => ({ ...core, core_id: core.cpu })),
      }
    : null,
});

export const buildVideo = (
  filename: string,
  overrides: Partial<Video> = {},
): Video => ({
  filename,
  width: 1920,
  height: 1080,
  fps: 30,
  frame_count: 900,
  codec: "h264",
  duration: 30,
  source: "auto",
  path: filename,
  ...overrides,
});

export const buildDefaultRecording = (
  filename: string,
  overrides: Partial<DefaultVideoRecording> = {},
): DefaultVideoRecording => ({
  filename,
  source: `https://example.com/samples/${filename}`,
  status: "available",
  hevc_filename: filename.replace(/\.mp4$/, "_h265.mp4"),
  conversion_status: "not_converted",
  ...overrides,
});

export const mockDownloadStart = async (
  page: Page,
  state: MockApiState,
  filename: string,
): Promise<void> => {
  await page.route("**/api/v1/videos/download-default", (route) => {
    const recording = state.defaultRecordings.find(
      (item) => item.filename === filename,
    );
    if (!recording) {
      return fulfillJson(route, { detail: "Recording not found" }, 404);
    }

    recording.status = "downloading";
    const response: DefaultVideoDownloadResponse = {
      filename,
      status: "queued",
    };
    return fulfillJson(route, response, 202);
  });
};

// At least one installed model keeps the "no models" warning toast out of the way.
const INSTALLED_MODEL: Model = {
  name: "yolo11s",
  display_name: "YOLO11s",
  category: "object_detection",
  source: "ultralytics",
  install_status: "installed",
};

/**
 * Mocks the ViPPET REST API with a mutable in-memory state.
 *
 * Tests can change the returned state at any time (e.g. to finish a download);
 * polling queries pick the change up on their next request. Unmocked endpoints
 * answer 404 so a missing mock fails visibly instead of hitting a real backend.
 */
export const mockApi = async (
  page: Page,
  initial: Partial<MockApiState> = {},
): Promise<MockApiState> => {
  const state: MockApiState = structuredClone({
    pipelines: initial.pipelines ?? [],
    devices: initial.devices ?? [buildCpuDevice(null)],
    models: initial.models ?? [INSTALLED_MODEL],
    videos: initial.videos ?? [],
    defaultRecordings: initial.defaultRecordings ?? [],
  });

  // Routes are matched in reverse registration order, so the catch-all goes first.
  await page.route("**/api/v1/**", (route) =>
    fulfillJson(route, { detail: "Not mocked in e2e tests" }, 404),
  );
  await page.route("**/metrics/stream", (route) => route.abort());

  await page.route("**/api/v1/devices", (route) =>
    fulfillJson(route, state.devices),
  );
  await page.route("**/api/v1/models", (route) =>
    fulfillJson(route, state.models),
  );
  await page.route("**/api/v1/videos", (route) =>
    fulfillJson(route, state.videos),
  );
  await page.route("**/api/v1/videos/default-recordings", (route) =>
    fulfillJson(route, state.defaultRecordings),
  );
  await page.route("**/api/v1/pipelines", (route) =>
    fulfillJson(route, state.pipelines),
  );
  await page.route("**/api/v1/pipelines/*", (route) => {
    const id = decodeURIComponent(
      new URL(route.request().url()).pathname.split("/").pop() ?? "",
    );
    const pipeline = state.pipelines.find((item) => item.id === id);
    return pipeline
      ? fulfillJson(route, pipeline)
      : fulfillJson(route, { detail: "Pipeline not found" }, 404);
  });
  await page.route("**/api/v1/pipelines/*/variants/*", (route) => {
    const segments = new URL(route.request().url()).pathname.split("/");
    const variantId = decodeURIComponent(segments.pop() ?? "");
    segments.pop();
    const pipelineId = decodeURIComponent(segments.pop() ?? "");
    const variant = state.pipelines
      .find((item) => item.id === pipelineId)
      ?.variants.find((item) => item.id === variantId);

    if (!variant || route.request().method() !== "PATCH") {
      return fulfillJson(route, { detail: "Variant not found" }, 404);
    }

    Object.assign(variant, route.request().postDataJSON() as VariantUpdate, {
      modified_at: new Date().toISOString(),
    });
    return fulfillJson(route, variant);
  });

  return state;
};
