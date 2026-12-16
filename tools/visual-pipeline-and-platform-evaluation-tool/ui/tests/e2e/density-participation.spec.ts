// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { expect, test } from "@playwright/test";
import type { DensityTestSpec } from "../../src/api/api.generated";
import {
  buildPipeline,
  buildVariant,
  fulfillJson,
  linearGraph,
  mockApi,
} from "./fixtures/api";

const pipelines = [
  buildPipeline({
    id: "pipeline-a",
    name: "Pipeline A",
    variants: [buildVariant({ pipeline_graph: linearGraph("a.mp4") })],
  }),
  buildPipeline({
    id: "pipeline-b",
    name: "Pipeline B",
    variants: [buildVariant({ pipeline_graph: linearGraph("b.mp4") })],
  }),
];

test.describe("Density tests - participation rates", () => {
  test("rates of rows using the same pipeline are changed independently", async ({
    page,
  }) => {
    await mockApi(page, { pipelines });
    await page.route("**/api/v1/tests/density", (route) =>
      fulfillJson(route, { job_id: "density-1" }, 202),
    );

    await page.goto("/tests/density");

    const classic = page.getByRole("tabpanel", { name: "Classic" });
    const rows = classic.getByTestId("density-pipeline-row");
    await expect(rows).toHaveCount(1);
    const firstRow = rows.nth(0);
    const firstRate = firstRow.getByRole("spinbutton", {
      name: "Participation Rate",
    });
    await expect(firstRate).toHaveValue("100");

    await classic.getByRole("button", { name: "Add Pipeline" }).click();
    await expect(rows).toHaveCount(2);
    const secondRow = rows.nth(1);
    const secondRate = secondRow.getByRole("spinbutton", {
      name: "Participation Rate",
    });
    await expect(firstRate).toHaveValue("50");
    await expect(secondRate).toHaveValue("50");

    // Both rows point at the same pipeline - the case that used to update the wrong row.
    const secondPipeline = secondRow.getByRole("combobox", {
      name: "Pipeline",
    });
    await secondPipeline.click();
    await page.getByRole("option", { name: "Pipeline A" }).click();
    await expect(secondPipeline).toHaveText("Pipeline A");

    await secondRate.fill("30");
    await expect(secondRate).toHaveValue("30");
    await expect(firstRate).toHaveValue("70");

    await firstRate.fill("80");
    await expect(firstRate).toHaveValue("80");
    await expect(secondRate).toHaveValue("20");

    const runRequest = page.waitForRequest(
      (request) =>
        request.method() === "POST" &&
        request.url().endsWith("/api/v1/tests/density"),
    );
    await page.getByRole("button", { name: "Run density test" }).click();

    const body = (await runRequest).postDataJSON() as DensityTestSpec;
    expect(body.pipeline_density_specs.map((spec) => spec.stream_rate)).toEqual(
      [80, 20],
    );
  });

  test("a single pipeline always gets 100%", async ({ page }) => {
    await mockApi(page, { pipelines });

    await page.goto("/tests/density");

    const classic = page.getByRole("tabpanel", { name: "Classic" });
    const rate = classic.getByRole("spinbutton", {
      name: "Participation Rate",
    });
    await rate.fill("40");

    await expect(rate).toHaveValue("100");
  });
});
