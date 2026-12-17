// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { expect, test } from "@playwright/test";

test("configures and removes Media Decode variants independently", async ({
  page,
}) => {
  const graph = { nodes: [], edges: [] };
  const variants = ["GPU", "CPU"].map((name) => ({
    id: name.toLowerCase(),
    name,
    pipeline_graph: graph,
    pipeline_graph_simple: graph,
    read_only: true,
    media_only: true,
  }));
  await page.route("**/api/v1/pipelines", (route) =>
    route.fulfill({
      json: [
        {
          id: "media-decode",
          name: "Media Decode",
          variants,
          tags: ["Media"],
          source: "PREDEFINED",
          type: "vision",
        },
      ],
    }),
  );

  await page.goto("/tests/performance");
  await expect(page.getByRole("combobox").nth(1)).toHaveText("GPU");
  await page.getByRole("spinbutton").first().fill("66");
  await page.getByRole("button", { name: "Add Pipeline" }).click();
  await page.getByRole("combobox").nth(3).click();
  await page.getByRole("option", { name: "CPU", exact: true }).click();
  await page.getByRole("spinbutton").nth(1).fill("101");
  await expect(page.getByRole("spinbutton").first()).toHaveValue("66");
  await expect(page.getByRole("spinbutton").nth(1)).toHaveValue("101");

  const firstRow = page
    .getByRole("spinbutton")
    .first()
    .locator("xpath=../../../..");
  await firstRow.locator("button").last().click();
  await expect(page.getByRole("spinbutton")).toHaveCount(1);
  await expect(page.getByRole("spinbutton")).toHaveValue("101");
  await expect(page.getByRole("combobox").nth(1)).toHaveText("CPU");
});
