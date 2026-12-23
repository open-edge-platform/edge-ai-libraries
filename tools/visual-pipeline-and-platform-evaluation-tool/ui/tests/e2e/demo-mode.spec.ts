import { expect, test } from "@playwright/test";
import { mockDemoApi } from "./fixtures/demo-api";

test.beforeEach(async ({ page }) => {
  await mockDemoApi(page);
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

for (const path of ["/tests/density", "/demo"]) {
  test(`requires a positive integer FPS target on ${path}`, async ({
    page,
  }) => {
    const demo = path === "/demo";
    await page.route("**/api/v1/tests/density", (route) =>
      route.fulfill({ status: 202, json: { job_id: "density-job" } }),
    );
    await page.route(
      "**/api/v1/jobs/tests/density/density-job/status",
      (route) =>
        route.fulfill({
          json: { id: "density-job", state: "RUNNING", iterations: [] },
        }),
    );
    await page.goto(path);
    if (demo) {
      await page.getByText("Simple NVR", { exact: true }).click();
      await page.getByRole("button", { name: "Next" }).click();
      const config = page.getByRole("button", { name: "Run Configuration" });
      if ((await config.getAttribute("aria-expanded")) !== "true")
        await config.click();
      await page
        .getByRole("button", { name: "Density Test", exact: true })
        .click();
    }

    const input = page.getByRole("spinbutton", { name: /target FPS/i });
    const run = page.getByRole("button", {
      name: demo ? "Run Test" : "Run density test",
      exact: true,
    });
    for (const invalid of ["0", "-1", "1.5", ""]) {
      await input.fill(invalid);
      await expect(input).toHaveValue(invalid);
      await expect(run).toBeDisabled();
    }
    if (demo) {
      await page.getByRole("button", { name: "Throughput Test" }).click();
      await expect(run).toBeEnabled();
      await page
        .getByRole("button", { name: "Density Test", exact: true })
        .click();
      await expect(run).toBeDisabled();
    }
    await input.fill("48");
    await expect(run).toBeEnabled();
    const request = page.waitForRequest(
      (req) => req.method() === "POST" && req.url().endsWith("/tests/density"),
    );
    await run.click();
    expect((await request).postDataJSON().fps_floor).toBe(48);
    await expect(
      page.getByRole("button", { name: "Stop", exact: true }),
    ).toBeEnabled();
  });
}
