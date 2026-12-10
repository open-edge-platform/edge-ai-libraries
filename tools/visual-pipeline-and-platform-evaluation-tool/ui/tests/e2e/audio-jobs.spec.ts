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

async function mockAudioApi(page: Page, audioJob: AudioJobStatus = job) {
  let starts = 0;
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    let body: unknown = [];
    if (path === "/api/v1/voice/pipelines")
      body = [
        {
          id: audioJob.pipeline_id,
          name: audioJob.pipeline_name,
          operation: audioJob.operation,
          type: "audio",
          required_models: ["Whisper Base"],
          variants: [{ id: "cpu", name: "CPU", device: "CPU" }],
          defaults: {
            audio: "sample.wav",
            language: "en",
            text: "Test speech",
            voice: "Ryan",
          },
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
        json: { job_id: audioJob.id, status: "RUNNING" },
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

test("displays a backend 408 received after the old browser deadline", async ({
  page,
}) => {
  test.setTimeout(150_000);
  await mockAudioApi(page);
  await page.route("**/variants/cpu/runs", async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 121_000));
    await route.fulfill({
      status: 408,
      json: { detail: "Audio upload or input staging timed out." },
    });
  });

  await startTranscription(page);

  await expect(page.getByRole("alert")).toHaveText(
    "Audio upload or input staging timed out.",
    { timeout: 135_000 },
  );
  await expect(
    page.getByRole("button", { name: "Transcribe", exact: true }),
  ).toBeEnabled();
  await expect(
    page.getByRole("button", { name: "Resume status checks" }),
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

for (const stopStatus of [409, 503]) {
  test(`handles stop HTTP ${stopStatus} after a failed TTS artifact download`, async ({
    page,
  }) => {
    const ttsJob: AudioJobStatus = {
      ...job,
      operation: "text_to_speech",
      state: "COMPLETED",
      artifact_available: true,
      artifact_url: "/api/v1/voice/artifacts/audio-test.wav",
    };
    const starts = await mockAudioApi(page, ttsJob);
    await page.route("**/jobs/audio/audio-test/status", (route) =>
      route.fulfill({ json: ttsJob }),
    );
    await page.route("**/voice/artifacts/audio-test.wav", (route) =>
      route.fulfill({ status: 503, json: { detail: "Artifact unavailable" } }),
    );
    await page.route("**/jobs/audio/audio-test", (route) => {
      expect(route.request().method()).toBe("DELETE");
      return route.fulfill({
        status: stopStatus,
        json: {
          detail:
            stopStatus === 409 ? "Job is no longer running" : "Unavailable",
        },
      });
    });

    await page.goto("/pipelines/audio/speech-to-text/cpu");
    const generate = page.getByRole("button", { name: "Generate speech" });
    await generate.click();
    await expect(page.getByRole("alert")).toBeVisible();
    await expect(generate).toBeDisabled();
    await page.getByRole("button", { name: "Stop job", exact: true }).click();

    if (stopStatus === 409) {
      await expect(generate).toBeEnabled();
      await expect(page.getByRole("alert")).not.toBeVisible();
      await expect(
        page.getByRole("button", { name: "Resume status checks" }),
      ).not.toBeVisible();
      await expect(
        page.getByText(
          "Audio job is already finished; pending result discarded",
        ),
      ).toBeVisible();
      await expect(
        page.getByText("Audio pipeline run cancelled", { exact: true }),
      ).not.toBeVisible();
      await generate.click();
      await expect.poll(starts).toBe(2);
    } else {
      await expect(
        page.getByText("Failed to stop Audio pipeline run", { exact: true }),
      ).toBeVisible();
      await expect(generate).toBeDisabled();
      await expect(
        page.getByRole("button", { name: "Resume status checks" }),
      ).toBeVisible();
      expect(starts()).toBe(1);
    }
  });
}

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
