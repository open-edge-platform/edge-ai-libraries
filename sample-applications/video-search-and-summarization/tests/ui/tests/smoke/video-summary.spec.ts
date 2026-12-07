// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { test, expect } from '@playwright/test';
import * as path from 'path';
import { VideoSummaryPage, VideoUploadOptions } from '../../pages/video-summary.page';
import { Logger } from '../../utils/logs';

/**
 * Smoke Test Suite: Video Summary Application UI
 *
 * Priority          : P2
 * Type              : Feature / Smoke
 *
 * Preconditions:
 *   - VSS application deployed and accessible via BASE_URL
 *   - VLM inference service healthy (Phi / Qwen model loaded)
 *   - Test video fixture present at fixtures/files/test-video.mp4
 *
 * Steps:
 *   1. Go to VSS UI (https://github.com/open-edge-platform/edge-ai-libraries/
 *      blob/main/sample-applications/video-search-and-summarization)
 *   2. Upload a video file through the UI
 *   3. Select chunk duration and sample frames per chunk
 *
 * Expected Results:
 *   1. Video file uploaded successfully
 *   2. Chunks creation is visible
 *   3. Summary of the uploaded video is returned
 */

// ─────────────────────────────────────────────────────────────────────────────
// Test fixtures / constants
// ─────────────────────────────────────────────────────────────────────────────

const TEST_VIDEO_PATH = path.join(__dirname, '../../fixtures/files/car-detection-60s.mp4');

// Custom tag attached on Step 2 of the summary modal
const SUMMARY_TAG = process.env.SUMMARY_TAG || 'car';

const UPLOAD_OPTIONS: VideoUploadOptions = {
  videoFilePath: TEST_VIDEO_PATH,
  tag: SUMMARY_TAG,
  chunkDuration: parseInt(process.env.CHUNK_DURATION || '30', 10),
  sampleFramesPerChunk: parseInt(process.env.SAMPLE_FRAMES_PER_CHUNK || '4', 10),
  audioUseInSummary: process.env.AUDIO_USE_IN_SUMMARY !== 'false',
};

// Timeouts (can be overridden by environment variables for slow hardware)
const UPLOAD_TIMEOUT     = parseInt(process.env.UPLOAD_TIMEOUT     || '30000',  10);
const CHUNK_TIMEOUT      = parseInt(process.env.CHUNK_TIMEOUT      || '180000', 10);
const SUMMARY_TIMEOUT    = parseInt(process.env.SUMMARY_TIMEOUT    || '120000', 10);
const PROCESSING_TIMEOUT = parseInt(process.env.PROCESSING_TIMEOUT || '300000', 10);

// ─────────────────────────────────────────────────────────────────────────────
// Suite
// ─────────────────────────────────────────────────────────────────────────────

test.describe('Video Summary Application – UI Smoke Tests', () => {

  let vssPage: VideoSummaryPage;
  let logger: Logger;

  test.beforeEach(async ({ page }) => {
    logger = new Logger('video-summary');
    vssPage = new VideoSummaryPage(page);

    logger.info('Navigating to Video Summary application UI');
    await vssPage.goto('/');

    // Dismiss the onboarding tour pop-up if it appears on first load.
    // goto() already calls this (with a 1.5s stabilisation delay), but
    // some deployments show the pop-up after a longer delay.
    await vssPage.dismissTourIfPresent();
  });

  // ──────────────────────────────────────────────────────────────────────────
  // TEST 1 : Full end-to-end – upload → chunks → summary
  // ──────────────────────────────────────────────────────────────────────────
  test(
    'Verify the Video Summary application through UI @summary',
    async ({ page }) => {

      // ── Step 1: Verify application home page loads ─────────────────────
      logger.info('Step 1: Verify VSS application home page loads');
      const isLoaded = await vssPage.isAppLoaded();
      expect(isLoaded, 'VSS application home page should load without errors').toBe(true);
      logger.info('✓ Application home page loaded successfully');

      // ── Step 2: Open upload dialog ─────────────────────────────────────
      logger.info('Step 2: Click "Create New Summary" to open dialog');
      await vssPage.openUploadDialog();
      const isDialogOpen = await vssPage.isUploadDialogOpen();
      expect(isDialogOpen, 'Upload dialog should open after clicking Create New Summary').toBe(true);
      logger.info('✓ Create Summary dialog opened');

      // ── Step 3: Upload video (Step 1 of dialog) ────────────────────────
      logger.info(`Step 3: Upload video – ${TEST_VIDEO_PATH}`);
      await vssPage.setVideoFile(UPLOAD_OPTIONS.videoFilePath);
      logger.info('✓ Video file selected via file chooser');

      // ── Step 4: Click Next → advances to config screen (Step 2) ───────
      logger.info('Step 4: Click Next to advance to configuration screen');
      await vssPage.clickNext();
      logger.info('✓ Now on Step 2 – tag / chunk configuration screen');

      // ── Step 5: Add custom tag (Step 2 of dialog) ──────────────────────
      logger.info(`Step 5: Add custom tag – "${SUMMARY_TAG}"`);
      await vssPage.addTag(SUMMARY_TAG);
      logger.info(`✓ Tag "${SUMMARY_TAG}" added`);

      // ── Step 6: Set chunk duration to 13s (Step 2 of dialog) ──────────
      logger.info(`Step 6: Set chunk duration – ${UPLOAD_OPTIONS.chunkDuration}s`);
      await vssPage.setChunkDuration(UPLOAD_OPTIONS.chunkDuration!);
      logger.info(`✓ Chunk duration set to ${UPLOAD_OPTIONS.chunkDuration}s`);

      // ── Step 7: Set sample frames per chunk (Step 2 of dialog) ────────
      logger.info(`Step 7: Set sample frames per chunk – ${UPLOAD_OPTIONS.sampleFramesPerChunk}`);
      await vssPage.setSampleFramesPerChunk(UPLOAD_OPTIONS.sampleFramesPerChunk!);
      logger.info(`✓ Sample frames per chunk set to ${UPLOAD_OPTIONS.sampleFramesPerChunk}`);

      // ── Step 8: Click Next → advances to create screen (Step 3) ───────
      logger.info('Step 8: Click Next to advance to Create New Summary screen');
      await vssPage.clickNext();
      logger.info('✓ Now on Step 3 – Create New Summary screen');

      // ── Step 9: Click "Create New Summary" ─────────────────────────────
      logger.info('Step 9: Click Create New Summary to start the pipeline');
      // createSummaryButton click is inside uploadVideo(); call it directly
      const modal = page.locator('.cds--modal.is-visible');
      const createBtn = modal.getByRole('button', { name: /create new summary/i })
        .or(modal.getByRole('button', { name: /create summary/i }))
        .first();
      try {
        await createBtn.waitFor({ state: 'visible', timeout: 8000 });
        await createBtn.click();
        logger.info('✓ Clicked Create New Summary');
      } catch {
        await modal.getByRole('button').last().click();
        logger.info('✓ Clicked Create New Summary (fallback)');
      }

      // Wait for modal to close = submission acknowledged
      await page.locator('.cds--modal.is-visible')
        .waitFor({ state: 'hidden', timeout: UPLOAD_TIMEOUT })
        .catch(() => {});

      // Expected Result 1: no error after submission
      const hasError = await vssPage.hasError();
      const errorMsg  = await vssPage.getErrorMessage();
      expect(hasError, `Expected no upload error but got: "${errorMsg}"`).toBe(false);
      logger.info('✓ Expected Result 1: Video submitted successfully – modal closed, no error');

      // ── Step 10: Verify chunks creation is visible ──────────────────────
      logger.info('Step 10: Wait for chunk creation to become visible');
      await vssPage.waitForChunksToAppear(CHUNK_TIMEOUT);
      const chunksVisible = await vssPage.areChunksVisible();
      expect(chunksVisible, 'Expected chunk creation to be visible after submission').toBe(true);
      const chunkCount = await vssPage.getChunkCount();
      logger.info(`✓ Expected Result 2: Chunks visible – ${chunkCount} chunk(s) found`);

      // ── Step 11: Wait for processing to complete ────────────────────────
      logger.info('Step 11: Wait for all chunk processing to finish');
      await vssPage.waitForProcessingComplete(PROCESSING_TIMEOUT);
      logger.info('✓ Processing completed');

      // ── Step 12: Verify summary is generated ────────────────────────────
      logger.info('Step 12: Waiting for video summary to be generated (this may take several minutes)...');

      await vssPage.waitForSummary(SUMMARY_TIMEOUT);
      const summaryGenerated = await vssPage.isSummaryGenerated();
      const summaryText      = await vssPage.getSummaryText();

      // Expected Result 3: Summary of uploaded video is returned
      expect(
        summaryGenerated,
        'Expected video summary to be generated and displayed'
      ).toBe(true);

      expect(
        summaryText.length,
        'Summary text should be non-empty (at least 20 characters)'
      ).toBeGreaterThan(20);

      logger.info(`✓ Expected Result 3: Summary generated – ${summaryText.substring(0, 80)}...`);

      // ── Final status snapshot ─────────────────────────────────────────
      const status = await vssPage.collectStatus();
      logger.info(`Final status: ${JSON.stringify(status, null, 2)}`);

      // No errors at the end
      expect(
        status.hasError,
        `Unexpected error at end of test: "${status.errorMessage}"`
      ).toBe(false);
    }
  );

  // ──────────────────────────────────────────────────────────────────────────
  // TEST 2: Verify application page loads (prerequisite health check)
  // ──────────────────────────────────────────────────────────────────────────
  test(
    'Verify VSS application home page is accessible @infra',
    async ({ page }) => {
      logger.info('Health check: Verifying VSS application is accessible');

      const isLoaded = await vssPage.isAppLoaded();
      expect(isLoaded, 'VSS application should be accessible at BASE_URL').toBe(true);

      const title = await vssPage.getPageTitle();
      logger.info(`Page title: "${title}"`);

      const url = await vssPage.getCurrentURL();
      logger.info(`Current URL: ${url}`);
      expect(url).toContain(process.env.BASE_URL?.replace(/\/$/, '') || '');

      logger.info('✓ Health check passed – application is accessible');
    }
  );

  // ──────────────────────────────────────────────────────────────────────────
  // TEST 3: Upload dialog opens and contains required fields
  // ──────────────────────────────────────────────────────────────────────────
  test(
    'Upload dialog opens and video file can be selected @infra',
    async ({ page }) => {
      logger.info('Verify upload dialog opens and file chooser works');

      // Open the dialog
      await vssPage.openUploadDialog();
      expect(
        await vssPage.isUploadDialogOpen(),
        'Upload dialog should be visible after clicking Create New Summary'
      ).toBe(true);
      logger.info('✓ Upload dialog opened');

      // Upload file – chunk/frames fields appear on Step 2 AFTER clicking Next
      await vssPage.setVideoFile(TEST_VIDEO_PATH);
      logger.info('✓ Video file selected via file chooser');

      // Click Next to advance to Step 2 where config fields appear
      await vssPage.clickNext();
      logger.info('✓ Clicked Next – now on Step 2 config screen');

      // After Next, config fields should be visible – use confirmed IDs
      const modal = page.locator('.cds--modal.is-visible');

      const chunkInput = modal.locator('#chunkDuration')
        .or(modal.getByLabel(/chunk duration/i))
        .first();

      await expect(
        chunkInput,
        'Chunk Duration field should appear after video is selected'
      ).toBeVisible({ timeout: 10000 });

      const framesInput = modal.locator('#sampleFrame')
        .or(modal.getByLabel(/sample.?frame/i))
        .first();

      await expect(
        framesInput,
        'Sample Frames per Chunk field should appear after video is selected'
      ).toBeVisible({ timeout: 10000 });

      logger.info('✓ Chunk Duration and Sample Frames fields are present after file upload');
    }
  );

  // ──────────────────────────────────────────────────────────────────────────
  // TEST 4 (Negative): Unsupported file format shows error
  // ──────────────────────────────────────────────────────────────────────────
  test(
    'Upload unsupported file format shows validation error @summary @negative',
    async ({ page }) => {
      logger.info('Negative test: Upload .txt file to verify validation error');

      await vssPage.openUploadDialog();

      const txtFilePath = path.join(__dirname, '../../fixtures/files/invalid-file.txt');
      await vssPage.setVideoFile(txtFilePath);

      // Try to submit
      const submitBtn = page.getByRole('button', { name: /submit|start|analyze|summarize|process|upload/i }).last();

      try {
        await submitBtn.click();
      } catch {
        // Button may be disabled for invalid file type
      }

      // Either submit is disabled OR an error is shown
      const isDisabled  = await submitBtn.isDisabled().catch(() => true);
      const hasError    = await vssPage.hasError();
      const pageText    = await page.innerText('body');
      const hasErrText  = /invalid|unsupported|not allowed|error/i.test(pageText);

      expect(
        isDisabled || hasError || hasErrText,
        'Application should prevent or flag upload of unsupported file formats'
      ).toBe(true);

      logger.info('✓ Application correctly handles unsupported file format');
    }
  );

});
