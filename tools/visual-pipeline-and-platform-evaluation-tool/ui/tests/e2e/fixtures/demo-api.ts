import type { Page } from "@playwright/test";
import { buildPipeline, mockApi } from "./api";

export const mockDemoApi = (page: Page) =>
  mockApi(page, {
    pipelines: [
      buildPipeline({
        id: "demo-pipeline",
        name: "Demo pipeline",
        description: "Pipeline used by the demo smoke tests.",
        source: "PREDEFINED",
        variants: [],
      }),
    ],
  });
