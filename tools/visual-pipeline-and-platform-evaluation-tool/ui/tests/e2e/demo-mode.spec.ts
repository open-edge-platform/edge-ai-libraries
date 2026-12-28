import { expect, test } from "@playwright/test";
import { mockDemoApi } from "./fixtures/demo-api";

test.beforeEach(async ({ page }) => {
  await mockDemoApi(page);
});

test("density result distinguishes a measured lower bound from a maximum", async ({
  page,
}) => {
  const warning =
    "Startup timed out at 128 streams. The reported 64 streams met the FPS target; the maximum was not established.";
  await page.route("**/api/v1/tests/density", (route) =>
    route.fulfill({ status: 202, json: { job_id: "partial-startup" } }),
  );
  await page.route(
    "**/api/v1/jobs/tests/density/partial-startup/status",
    (route) =>
      route.fulfill({
        json: {
          id: "partial-startup",
          state: "COMPLETED",
          per_stream_fps: 32,
          total_streams: 64,
          details: ["Density test completed successfully", warning],
        },
      }),
  );
  await page.goto("/tests/density");
  await page.getByRole("button", { name: "Run density test" }).click();
  await expect(page.getByText(warning, { exact: true })).toBeVisible();
  await expect(
    page.getByText("Total Streams: 64", { exact: true }),
  ).toBeVisible();
});

test.describe("Demo mode", () => {
  test("opens the demo mode landing screen", async ({ page }) => {
    await page.goto("/demo");

    await expect(
      page.getByRole("heading", {
        name: /Intel.*Visual Pipeline and Platform Evaluation Tool.*ViPPET/i,
      }),
    ).toBeVisible();

    await expect(page.getByRole("button", { name: /^Exit$/i })).toBeVisible();
  });

  test("Exit button returns the user to the dashboard", async ({ page }) => {
    await page.goto("/demo");

    await page.getByRole("button", { name: /^Exit$/i }).click();

    await expect(page).toHaveURL(/\/(?:$|#)/);
  });
});
