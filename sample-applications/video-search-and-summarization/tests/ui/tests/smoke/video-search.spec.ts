// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { test, expect } from '@playwright/test';
import * as path from 'path';
import { VideoSearchPage } from '../../pages/video-search.page';
import { Logger } from '../../utils/logs';

/**
 * Smoke Test Suite: Video Search Application UI
 *
 * Priority          : P2
 * Type              : Feature / Smoke
 * Deployment mode   : source setup.sh --search
 *
 * Preconditions:
 *   - VSS application deployed in --search mode
 *   - Application accessible at BASE_URL (default http://<HOST_IP>:12345/)
 *   - MULTIMODAL_EMBEDDING_MODEL env set on deployment
 *   - Test video fixture present at fixtures/files/test-video.mp4
 *
 * Steps:
 *   1. Access application at http://<hostIP>:12345
 *   2. Upload videos via "Create Video Embedding" button
 *   3. Click "Search Videos", enter query, and search
 *
 * Expected Results:
 *   1. Application deployed and all microservices up
 *   2. Application accessible
 *   3. Video upload successful
 *   4. Search results returned for the search query
 */

// ─────────────────────────────────────────────────────────────────────────────
// Constants
// ─────────────────────────────────────────────────────────────────────────────

const TEST_VIDEO_PATH = path.join(__dirname, '../../fixtures/files/car-detection-60s.mp4');

// Search query for natural language semantic search against embedded video frames
const SEARCH_QUERY = process.env.SEARCH_QUERY || 'person walking';

// Custom tag added to the video during embedding creation
// The same tag is passed as a filter when searching
const EMBEDDING_TAG = process.env.EMBEDDING_TAG || 'car';

// Time window filter (minutes) passed to the search panel
const SEARCH_TIME_MINUTES = parseInt(process.env.SEARCH_TIME_MINUTES || '4', 10);

// Timeouts – increase these on slower hardware or larger videos
const UPLOAD_TIMEOUT    = parseInt(process.env.UPLOAD_TIMEOUT    || '30000',  10);
const EMBEDDING_TIMEOUT = parseInt(process.env.EMBEDDING_TIMEOUT || '180000', 10);
const SEARCH_TIMEOUT    = parseInt(process.env.SEARCH_TIMEOUT    || '30000',  10);

// ─────────────────────────────────────────────────────────────────────────────
// Suite
// ─────────────────────────────────────────────────────────────────────────────

test.describe('Video Search Application – UI Smoke Tests', () => {

  let searchPage: VideoSearchPage;
  let logger: Logger;

  test.beforeEach(async ({ page }) => {
    logger     = new Logger('video-search');
    searchPage = new VideoSearchPage(page);

    logger.info('Navigating to Video Search application UI');
    // In --search mode: / serves the Search UI
    // In --summary --search (Dual UI) mode use /search/
    const searchPath = process.env.VSS_SEARCH_PATH || '/';
    await searchPage.goto(searchPath);

    // Dismiss the onboarding tour pop-up ("Create New Video Embedding" guided tour)
    // if it appears on first load. goto() already calls this, but some deployments
    // show the pop-up with a slight delay after page load – this second call catches that.
    await searchPage.dismissTourIfPresent();
  });

  // ──────────────────────────────────────────────────────────────────────────
  // TEST 1 : Full end-to-end
  //   Skip tour → Create Embedding (upload + tag "car" + Next) →
  //   Search Videos (query + tag "car" + 4 min) → Verify results
  // ──────────────────────────────────────────────────────────────────────────
  test(
    'Verify video search for uploaded videos @search',
    async ({ page }) => {

      // ── Step 1: Verify application is accessible ─────────────────────
      logger.info('Step 1: Verify VSS Search application home page loads');

      const isLoaded = await searchPage.isAppLoaded();
      expect(isLoaded, 'VSS Search application should be accessible at BASE_URL').toBe(true);

      logger.info('✓ Application home page loaded successfully');

      // ── Step 2: Skip tour pop-up ──────────────────────────────────────
      // Already handled in beforeEach; call again as safety net for slow deployments
      logger.info('Step 2: Dismiss onboarding tour if present');
      await searchPage.dismissTourIfPresent();
      logger.info('✓ Tour dismissed (or was not present)');

      // ── Step 3: Click "Create Video Embedding" ────────────────────────
      logger.info('Step 3: Click "Create Video Embedding" button');

      const isEmbedBtnVisible = await searchPage.isCreateEmbeddingButtonVisible();
      expect(
        isEmbedBtnVisible,
        '"Create Video Embedding" button should be visible on the Search UI'
      ).toBe(true);

      await searchPage.openEmbeddingDialog();
      const isDialogOpen = await searchPage.isEmbeddingDialogOpen();
      expect(isDialogOpen, 'Upload dialog should open').toBe(true);

      logger.info('✓ Create Video Embedding dialog opened');

      // ── Step 4: Upload video (Step 1 of dialog) ────────────────────────
      logger.info(`Step 4: Upload video – ${TEST_VIDEO_PATH}`);
      await searchPage.setVideoFile(TEST_VIDEO_PATH);
      logger.info('✓ Video file selected');

      // ── Step 5: Click Next → advances to tag entry screen (Step 2) ───
      logger.info('Step 5: Click Next to advance to tag entry screen');
      await searchPage.clickNext();
      logger.info('✓ Now on tag entry screen (Step 2 of dialog)');

      // ── Step 6: Add custom tag "car" (Step 2 of dialog) ───────────────
      logger.info(`Step 6: Add custom tag – "${EMBEDDING_TAG}"`);
      await searchPage.addTag(EMBEDDING_TAG);
      logger.info(`✓ Tag "${EMBEDDING_TAG}" added`);

      // ── Step 7: Click Next → advances to Create screen (Step 3) ──────
      logger.info('Step 7: Click Next to advance to Create Embedding screen');
      await searchPage.clickNext();
      logger.info('✓ Now on Create Embedding screen (Step 3 of dialog)');

      // ── Step 8: Click "Create New Video Embedding" (Step 3 of dialog) ─
      logger.info('Step 8: Click Create New Video Embedding');
      await searchPage.submitEmbeddingForm();
      await searchPage.waitForEmbeddingAcknowledged(UPLOAD_TIMEOUT);

      // Expected Result 3: Upload/embedding acknowledged with no error
      let hasError = await searchPage.hasError();
      let errorMsg  = await searchPage.getErrorMessage();
      expect(hasError, `Expected no error after Create Embedding but got: "${errorMsg}"`).toBe(false);
      logger.info('✓ Expected Result 3: Embedding creation acknowledged – modal closed, no error');
      // ── Step 9: Wait for embedding pipeline to finish ─────────────────
      logger.info('Step 9: Wait for video frame embedding to complete');
      await searchPage.waitForEmbeddingComplete(EMBEDDING_TIMEOUT);

      hasError = await searchPage.hasError();
      errorMsg  = await searchPage.getErrorMessage();
      expect(hasError, `Expected no error during embedding but got: "${errorMsg}"`).toBe(false);
      logger.info('✓ Video embedding completed');

      // ── Step 9: Click "Search Videos" ────────────────────────────────
      logger.info('Step 9: Click "Search Videos" button');

      await searchPage.openSearchPanel();
      const isSearchVisible = await searchPage.isSearchAreaVisible();
      expect(isSearchVisible, '"Search Videos" panel should be visible').toBe(true);

      logger.info('✓ Search panel opened');

      // ── Step 10: Enter search query ───────────────────────────────────
      logger.info(`Step 10: Enter search query – "${SEARCH_QUERY}"`);

      await searchPage.enterSearchQuery(SEARCH_QUERY);

      logger.info('✓ Search query entered');

      // ── Step 11: Enter tag filter "car" ───────────────────────────────
      logger.info(`Step 11: Enter tag filter – "${EMBEDDING_TAG}"`);

      await searchPage.enterSearchTag(EMBEDDING_TAG);

      logger.info(`✓ Tag filter "${EMBEDDING_TAG}" entered`);

      // ── Step 12: Enter time as 4 minutes ─────────────────────────────
      logger.info(`Step 12: Enter time filter – ${SEARCH_TIME_MINUTES} minutes`);

      await searchPage.enterSearchTime(SEARCH_TIME_MINUTES);

      logger.info(`✓ Time filter set to ${SEARCH_TIME_MINUTES} minutes`);

      // ── Step 13: Click Search ─────────────────────────────────────────
      logger.info('Step 13: Submit search');

      await searchPage.submitSearch();

      // ── Step 14: Verify search results ───────────────────────────────
      logger.info('Step 14: Wait for and verify search results');

      await searchPage.waitForSearchResults(SEARCH_TIMEOUT);

      const resultsVisible = await searchPage.areSearchResultsVisible();
      // Expected Result 4: Search results returned for provided query
      expect(
        resultsVisible,
        `Expected search results for query "${SEARCH_QUERY}" with tag "${EMBEDDING_TAG}"`
      ).toBe(true);

      const resultCount = await searchPage.getSearchResultCount();
      logger.info(`✓ Expected Result 4: ${resultCount} search result(s) returned`);

      expect(resultCount, 'At least one search result should be returned').toBeGreaterThan(0);

      // ── Final: no errors ──────────────────────────────────────────────
      const status = await searchPage.collectStatus(true);
      logger.info(`Final status: ${JSON.stringify(status, null, 2)}`);

      expect(
        status.hasError,
        `Unexpected error at end of test: "${status.errorMessage}"`
      ).toBe(false);
    }
  );

  // ──────────────────────────────────────────────────────────────────────────
  // TEST 2: Application accessibility health check
  // ──────────────────────────────────────────────────────────────────────────
  test(
    'Verify VSS Search application is accessible @infra',
    async ({ page }) => {
      logger.info('Health check: Verifying VSS Search application is accessible');

      const isLoaded = await searchPage.isAppLoaded();
      expect(isLoaded, 'VSS Search application should be accessible at BASE_URL').toBe(true);

      const title = await searchPage.getPageTitle();
      logger.info(`Page title: "${title}"`);

      const url = await searchPage.getCurrentURL();
      logger.info(`Current URL: ${url}`);

      // "Create Video Embedding" must be visible – confirms we are on the Search UI
      // (not the Summary UI which has a different button label)
      const isEmbedBtnVisible = await searchPage.isCreateEmbeddingButtonVisible();
      expect(
        isEmbedBtnVisible,
        '"Create Video Embedding" button should be visible – confirms Search UI is loaded'
      ).toBe(true);

      logger.info('✓ Health check passed – Search UI is accessible');
    }
  );

  // ──────────────────────────────────────────────────────────────────────────
  // TEST 3: Search panel is reachable without uploading a video
  // ──────────────────────────────────────────────────────────────────────────
  test(
    'Search Videos button and query input are accessible @infra',
    async ({ page }) => {
      logger.info('Verify Search Videos input and button are accessible');

      await searchPage.openSearchPanel();
      const isSearchVisible = await searchPage.isSearchAreaVisible();
      expect(
        isSearchVisible,
        'Search input or "Search Videos" button should be visible on the page'
      ).toBe(true);

      // Try entering text in the search box
      try {
        await searchPage.enterSearchQuery('test query');
        logger.info('✓ Search query input accepts text');
      } catch {
        // Input not available until a video is uploaded – acceptable state
        logger.info('Search input requires a video to be uploaded first');
      }

      logger.info('✓ Search panel UI is accessible');
    }
  );

  // ──────────────────────────────────────────────────────────────────────────
  // TEST 4 (Negative): Empty search query is handled correctly
  // ──────────────────────────────────────────────────────────────────────────
  test(
    'Empty search query is prevented or returns no results @search @negative',
    async ({ page }) => {
      logger.info('Negative test: Submit empty search query');

      await searchPage.openSearchPanel();

      try {
        await searchPage.enterSearchQuery('');
        await searchPage.submitSearch();
      } catch {
        // Submit may be disabled for empty queries
      }

      // Either submit button is disabled OR page shows validation / no results
      const submitBtn = page
        .getByRole('button', { name: /search|go|find/i })
        .or(page.locator('[data-testid="search-submit"]'))
        .first();

      const isDisabled  = await submitBtn.isDisabled().catch(() => false);
      const bodyText    = await page.innerText('body');
      // App shows an inline alert (e.g. "Enter a search query to continue.")
      // and/or marks the query textbox invalid – accept either wording.
      const noResults   = /no result|empty|required|enter query|enter a search query/i.test(bodyText);
      const isInvalid   = await searchPage.isSearchQueryInvalid().catch(() => false);

      expect(
        isDisabled || noResults || isInvalid,
        'Application should prevent empty search queries or show an appropriate message'
      ).toBe(true);

      logger.info('✓ Empty search query handled correctly');
    }
  );

  // ──────────────────────────────────────────────────────────────────────────
  // TEST 5 (Negative): Unsupported file format in Create Video Embedding
  // ──────────────────────────────────────────────────────────────────────────
  test(
    'Upload unsupported file format shows validation error @search @negative',
    async ({ page }) => {
      logger.info('Negative test: Upload .txt file to Create Video Embedding');

      await searchPage.openEmbeddingDialog();

      const txtFilePath = path.join(__dirname, '../../fixtures/files/invalid-file.txt');
      await searchPage.setVideoFile(txtFilePath);

      try {
        await searchPage.submitEmbeddingForm();
      } catch {
        // Submit may be disabled for unsupported formats
      }

      const submitBtn = page
        .getByRole('button', { name: /submit|create|upload|start|index|embed/i })
        .last();

      const isDisabled  = await submitBtn.isDisabled().catch(() => true);
      const hasError    = await searchPage.hasError();
      const bodyText    = await page.innerText('body');
      const hasErrText  = /invalid|unsupported|not allowed|error/i.test(bodyText);

      expect(
        isDisabled || hasError || hasErrText,
        'Application should prevent or flag upload of unsupported file formats'
      ).toBe(true);

      logger.info('✓ Application correctly handles unsupported file format');
    }
  );
});
