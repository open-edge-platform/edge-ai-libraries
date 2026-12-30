// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { test, expect } from '@playwright/test';
import * as path from 'path';
import { VideoSummaryPage } from '../../pages/video-summary.page';
import { Logger } from '../../utils/logs';

/**
 * Test Suite: Video Summary – Audio & Recent Uploads
 *
 * Covers:
 *   - Reuse of an uploaded video for summarization
 *   - Audio transcript checkbox checked when AUDIO_USE_FULL_TRANSCRIPT_SUMMARY=true
 *   - Headphone icon next to each chunk
 *   - Headphone icon next to the final summary
 *
 * Preconditions:
 *   - VSS deployed in --summary mode (HOST_IP set in .env or via $env:HOST_IP)
 *   - At least one video previously summarised (for recent uploads test)
 *   - Test video present at fixtures/files/parking-60s.mp4
 *   - Headphone tests use fixtures/files/war-trailer-audio.mp4 (downloaded by global-setup)
 */

const TEST_VIDEO_PATH = path.join(__dirname, '../../fixtures/files/parking-60s.mp4');

// Headphone (audio transcript) tests need a video with an audio track.
const AUDIO_VIDEO_PATH = path.join(__dirname, '../../fixtures/files/war-trailer-audio.mp4');

const SUMMARY_TAG      = process.env.SUMMARY_TAG      || 'car';
const CHUNK_DURATION   = parseInt(process.env.CHUNK_DURATION           || '30', 10);
const SAMPLE_FRAMES    = parseInt(process.env.SAMPLE_FRAMES_PER_CHUNK  || '4',  10);
const UPLOAD_TIMEOUT   = parseInt(process.env.UPLOAD_TIMEOUT           || '30000',  10);
const CHUNK_TIMEOUT    = parseInt(process.env.CHUNK_TIMEOUT            || '180000', 10);
const SUMMARY_TIMEOUT  = parseInt(process.env.SUMMARY_TIMEOUT          || '120000', 10);

// ─────────────────────────────────────────────────────────────────────────────
// Shared helper: full 3-step summary creation flow
// ─────────────────────────────────────────────────────────────────────────────
async function createSummaryWithNewUpload(
  vssPage: VideoSummaryPage,
  logger: Logger,
  options: { enableAudio?: boolean; videoPath?: string } = {}
) {
  await vssPage.openUploadDialog();
  await vssPage.setVideoFile(options.videoPath ?? TEST_VIDEO_PATH);
  await vssPage.clickNext();                          // Step 1 → Step 2
  await vssPage.addTag(SUMMARY_TAG);
  await vssPage.setChunkDuration(CHUNK_DURATION);
  await vssPage.setSampleFramesPerChunk(SAMPLE_FRAMES);
  if (options.enableAudio) {
    await vssPage.enableAudioTranscript();
    logger.info('Audio transcript checkbox enabled');
  }
  await vssPage.clickNext();                          // Step 2 → Step 3
  await vssPage.startSummary(UPLOAD_TIMEOUT);
}

// ─────────────────────────────────────────────────────────────────────────────
// Suite
// ─────────────────────────────────────────────────────────────────────────────

test.describe('Video Summary – Audio & Recent Uploads', () => {

  let vssPage: VideoSummaryPage;
  let logger: Logger;

  test.beforeEach(async ({ page }) => {
    logger  = new Logger('video-summary-audio');
    vssPage = new VideoSummaryPage(page);
    await vssPage.goto('/');
    await vssPage.dismissTourIfPresent();
  });

  // ──────────────────────────────────────────────────────────────────────────
  // Reuse video from recent uploads
  // ──────────────────────────────────────────────────────────────────────────
  test(
    'Validate reuse of uploaded video for summarization @summary',
    async () => {
      logger.info('Step 1: Verify app loaded');
      expect(await vssPage.isAppLoaded(), 'App should be accessible').toBe(true);
      logger.info('✓ App loaded');

      // ── Step 2: Open dialog and switch to Recent Uploads ──────────────
      logger.info('Step 2: Open New summary and find recent uploads');
      await vssPage.openRecentUploads();

      // ── Step 3: Select a previously uploaded video ─────────────────────
      logger.info('Step 3: Select first video from recent uploads list');
      const selectedVideo = await vssPage.selectFirstRecentUpload();
      logger.info(`✓ Selected video: "${selectedVideo}"`);

      // ── Step 4: Configure and submit ──────────────────────────────────
      logger.info('Step 4: Configure chunk settings and create summary');
      await vssPage.clickNext();
      await vssPage.setChunkDuration(CHUNK_DURATION);
      await vssPage.setSampleFramesPerChunk(SAMPLE_FRAMES);
      await vssPage.clickNext();

      await vssPage.startSummary(UPLOAD_TIMEOUT);

      expect(await vssPage.hasError(), 'No error expected after summary creation').toBe(false);
      logger.info('✓ Summary creation started from recent upload');

      // ── Step 5: Wait for summary ──────────────────────────────────────
      logger.info('Step 5: Wait for summary generation');
      await vssPage.waitForChunksToAppear(CHUNK_TIMEOUT);
      await vssPage.waitForSummary(SUMMARY_TIMEOUT);

      expect(await vssPage.isSummaryGenerated(), 'Summary should be generated').toBe(true);
      logger.info('✓ Expected Result: Summary generated from reused video');
    }
  );

  // ──────────────────────────────────────────────────────────────────────────
  // Audio transcript checkbox is checked when flag enabled
  // ──────────────────────────────────────────────────────────────────────────
  test(
    'Full audio transcript summary is enabled by default @summary',
    async () => {
      logger.info('Step 1: Verify app loaded');
      expect(await vssPage.isAppLoaded()).toBe(true);

      // ── Step 2: Open dialog, upload, advance to config screen ──────────
      logger.info('Step 2: Open dialog and advance to Step 2 (config screen)');
      await vssPage.openUploadDialog();
      await vssPage.setVideoFile(TEST_VIDEO_PATH);
      await vssPage.clickNext();    // Step 1 → Step 2 (config screen)

      // ── Step 3: Expand Audio Settings and verify checkbox state ────────
      logger.info('Step 3: Expand Audio Settings section');
      await vssPage.expandAudioSettings();

      const isChecked = await vssPage.isAudioTranscriptChecked();
      logger.info(`Audio transcript checkbox state: ${isChecked ? 'CHECKED' : 'UNCHECKED'}`);

      // The default deployment enables PM_AUDIO_USE_FULL_TRANSCRIPT_SUMMARY.
      expect(
        isChecked,
        'Full transcript switch should be on when PM_AUDIO_USE_FULL_TRANSCRIPT_SUMMARY=true'
      ).toBe(true);

      logger.info('✓ Expected Result: Audio transcript checkbox is checked as expected');
    }
  );

  // ──────────────────────────────────────────────────────────────────────────
  // Headphone icon next to each chunk
  // ──────────────────────────────────────────────────────────────────────────
  test(
    'A chunk with speech can display its transcript @summary',
    async ({ page }) => {
      logger.info('Step 1: Verify app loaded');
      expect(await vssPage.isAppLoaded()).toBe(true);

      // ── Step 2: Create summary with audio enabled ─────────────────────
      logger.info('Step 2: Create summary with audio transcript enabled');
      await createSummaryWithNewUpload(vssPage, logger, { enableAudio: true, videoPath: AUDIO_VIDEO_PATH });

      // ── Step 3: Wait for chunks ───────────────────────────────────────
      logger.info('Step 3: Wait for chunk processing to complete');
      await vssPage.waitForChunksToAppear(CHUNK_TIMEOUT);
      await vssPage.waitForSummary(SUMMARY_TIMEOUT);

      // ── Step 4: Verify headphone icons next to chunks ─────────────────
      logger.info('Step 4: Check headphone icons next to chunks');
      const iconCount = await vssPage.getChunkHeadphoneIconCount();
      logger.info(`Headphone icons found next to chunks: ${iconCount}`);

      expect(
        iconCount,
        'At least one headphone icon should be visible next to chunk cards'
      ).toBeGreaterThan(0);

      // ── Step 5: Open and verify the chunk transcript ───────────────────
      logger.info('Step 5: Click headphone icon to open audio transcript popup');
      await vssPage.clickChunkHeadphoneIcon(0);

      const transcript = page.getByRole('dialog', { name: /^Audio Transcript - Chunk / });
      await expect(transcript.locator('pre')).toHaveText(/\S/);
    }
  );

  // ──────────────────────────────────────────────────────────────────────────
  // Headphone icon next to final summary
  // ──────────────────────────────────────────────────────────────────────────
  test(
    'Headphone icon is present next to the final summary @summary',
    async ({ page }) => {
      logger.info('Step 1: Verify app loaded');
      expect(await vssPage.isAppLoaded()).toBe(true);

      // ── Step 2: Create summary with audio enabled ─────────────────────
      logger.info('Step 2: Create summary with audio transcript enabled');
      await createSummaryWithNewUpload(vssPage, logger, { enableAudio: true, videoPath: AUDIO_VIDEO_PATH });

      // ── Step 3: Wait for full summary ────────────────────────────────
      logger.info('Step 3: Wait for summary generation to complete');
      await vssPage.waitForChunksToAppear(CHUNK_TIMEOUT);
      await vssPage.waitForSummary(SUMMARY_TIMEOUT);

      // ── Step 4: Verify headphone icon next to final summary ────────────
      logger.info('Step 4: Check headphone icon next to final summary');
      const iconVisible = await vssPage.isFinalSummaryHeadphoneIconVisible();
      logger.info(`Final summary headphone icon visible: ${iconVisible}`);

      expect(
        iconVisible,
        'Headphone icon should be visible next to the final summary'
      ).toBe(true);

      // ── Step 5: Click icon and verify popup + download ─────────────────
      logger.info('Step 5: Click final summary headphone icon');
      await vssPage.clickFinalSummaryHeadphoneIcon();

      const transcript = page.getByRole('dialog', { name: 'Audio Transcript Summary', exact: true });
      await expect(transcript.getByRole('paragraph').first()).toHaveText(/\S/);
      const [download] = await Promise.all([
        page.waitForEvent('download'),
        transcript.locator('button[data-tooltip="Download Audio Summary"]').click(),
      ]);
      expect(download.suggestedFilename()).toMatch(/^audio_summary_.+\.md$/);
    }
  );
});
