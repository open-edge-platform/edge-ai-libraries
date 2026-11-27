// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { expect, test, type Page } from "@playwright/test";
import type { AudioJobStatus } from "../../src/api/api.generated";

const job: AudioJobStatus = {
  id: "audio-test",
  pipeline_id: "speech-to-text",
  pipeline_name: "Speech to Text",
  operation: "speech_to_text",
  variant_id: "cpu",
  variant_name: "CPU",
  device: "CPU",
  state: "RUNNING",
  created_at: "2026-11-27T09:00:00Z",
  modified_at: "2026-11-27T09:00:01Z",
  artifact_available: false,
};

async function mockAudioApi(page: Page) {
  let starts = 0;
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    let body: unknown = [];
    if (path === "/api/v1/voice/pipelines")
      body = [
        {
          id: job.pipeline_id,
          name: job.pipeline_name,
          operation: job.operation,
          type: "audio",
          required_models: ["Whisper Base"],
          variants: [{ id: "cpu", name: "CPU", device: "CPU" }],
          defaults: { audio: "sample.wav", language: "en" },
        },
      ];
    else if (path === "/api/v1/voice/recordings")
      body = [{ filename: "sample.wav", duration_seconds: 1 }];
    else if (path === "/api/v1/models/check-status")
      body = {
        models: [
          {
            name: "Whisper Base",
            display_name: "Whisper Base",
            install_status: "installed",
          },
        ],
      };
    else if (path.endsWith("/runs")) {
      starts += 1;
      return route.fulfill({
        status: 202,
        json: { job_id: job.id, status: "RUNNING" },
      });
    }
    return route.fulfill({ json: body });
  });
  return () => starts;
}

async function startTranscription(page: Page) {
  await page.goto("/pipelines/audio/speech-to-text/cpu");
  await page.getByRole("button", { name: "Transcribe", exact: true }).click();
}

test("reports explicit cancellation rather than successful completion", async ({
  page,
}) => {
  await mockAudioApi(page);
  await page.route("**/jobs/audio/audio-test/status", (route) =>
    route.fulfill({ json: { ...job, state: "CANCELLED" } }),
  );

  await startTranscription(page);

  await expect(
    page.getByText("Audio pipeline run cancelled", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByText("Audio pipeline run completed", { exact: true }),
  ).not.toBeVisible();
});

test("resumes a failed status request without creating another job", async ({
  page,
}) => {
  const starts = await mockAudioApi(page);
  let reads = 0;
  await page.route("**/jobs/audio/audio-test/status", (route) => {
    reads += 1;
    return reads === 1
      ? route.fulfill({ status: 503, json: { detail: "Status unavailable" } })
      : route.fulfill({
          json: {
            ...job,
            state: "COMPLETED",
            transcript: "Recovered transcript",
          },
        });
  });

  await startTranscription(page);
  await page.getByRole("button", { name: "Resume status checks" }).click();

  await expect(
    page.getByRole("textbox", { name: "Transcription" }),
  ).toHaveValue("Recovered transcript");
  expect(starts()).toBe(1);
});

test("does not mistake an invalid completed result for cancellation", async ({
  page,
}) => {
  await mockAudioApi(page);
  await page.route("**/jobs/audio/audio-test/status", (route) =>
    route.fulfill({ json: { ...job, state: "COMPLETED" } }),
  );

  await startTranscription(page);

  await expect(page.getByRole("alert")).toContainText(
    "The Audio job did not produce a transcript.",
  );
  await expect(
    page.getByText("Audio pipeline run cancelled", { exact: true }),
  ).not.toBeVisible();
});

test("does not abort polling at the old synchronous browser deadline", async ({
  page,
}) => {
  await mockAudioApi(page);
  await page.clock.install();
  await page.route("**/jobs/audio/audio-test/status", (route) =>
    route.fulfill({ json: job }),
  );

  await startTranscription(page);
  await expect(
    page.getByRole("button", { name: "Stop", exact: true }),
  ).toBeVisible();
  await page.clock.fastForward(1_211_000);

  await expect(
    page.getByRole("button", { name: "Stop", exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("alert")).not.toBeVisible();
});
