// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { Page, Locator, expect } from '@playwright/test';
import { BasePage } from './base.page';

/**
 * VideoSummaryPage - Page Object for the VSS (Video Search and Summarization) application
 *
 * Application URL: http://<HOST_IP>:12345/
 * GitHub: https://github.com/open-edge-platform/edge-ai-libraries/tree/main/sample-applications/video-search-and-summarization
 *
 * Covers:
 * - Upload a video file
 * - Configure chunk duration and sample frames per chunk
 * - Verify chunks are created
 * - Verify video summary is generated
 */

export interface VideoUploadOptions {
  videoFilePath: string;
  tag?: string;                     // custom tag added on step 2 (e.g. 'car')
  chunkDuration?: number;           // seconds per chunk (e.g. 13)
  sampleFramesPerChunk?: number;    // frames per chunk (e.g. 2)
  audioUseInSummary?: boolean;
}

export interface VideoStatus {
  isUploaded: boolean;
  chunksVisible: boolean;
  chunkCount?: number;
  summaryGenerated: boolean;
  summaryText?: string;
  hasError: boolean;
  errorMessage?: string;
}

export class VideoSummaryPage extends BasePage {

  // ─────────────────────────────────────────────────────────────
  // Locator definitions — stable-first strategy
  // Role > ARIA label > Placeholder > Text > test-id > CSS
  // ─────────────────────────────────────────────────────────────

  /**
   * "Create New Summary" button on the VSS Summary home page.
   *
   * Primary: data-tour="create-summary-button"  ← same attribute used by search UI
   * Fallbacks: exact text → broad regex → generic upload labels
   */
  private get uploadButton(): Locator {
    return this.page.locator('[data-tour="create-summary-button"]');
  }

  /** File input fallback (direct access if visible) */
  private get fileInput(): Locator {
    return this.page.locator('input[type="file"]').first();
  }

  /**
   * "Upload New Video" clickable div inside the Create Summary dialog.
   * Rendered as a <div> (not a <button>), scoped to the open Carbon modal.
   * Clicking it triggers the OS file picker which Playwright intercepts.
   */
  private get uploadNewVideoDiv(): Locator {
    return this.page
      .locator('.cds--modal.is-visible')
      .getByText('Upload New Video', { exact: true })
      .first();
  }

  /** Chunk duration numeric input inside the open Carbon modal — confirmed id="chunkDuration" */
  private get chunkDurationInput(): Locator {
    const modal = this.page.locator('.cds--modal.is-visible');
    return (
      modal.locator('#chunkDuration')
        .or(modal.getByLabel(/chunk duration/i))
        .or(modal.getByPlaceholder(/chunk duration/i))
        .or(modal.locator('[data-testid="chunk-duration"]'))
        .first()
    );
  }

  /** Sample frames per chunk input inside the open Carbon modal */
  private get sampleFramesInput(): Locator {
    const modal = this.page.locator('.cds--modal.is-visible');
    return (
      // Confirmed from debug: id="sampleFrame" is the visible number input for frames
      modal.locator('#sampleFrame')
        .or(modal.getByLabel(/sample.?frame/i))
        .or(modal.getByPlaceholder(/sample.?frame/i))
        .or(modal.locator('[data-testid="sample-frames"]'))
        .first()
    );
  }

  /** "Use Audio in Summary" checkbox inside the open Carbon modal */
  private get audioCheckbox(): Locator {
    const modal = this.page.locator('.cds--modal.is-visible');
    return modal.getByLabel(/use audio/i).or(modal.getByLabel(/audio.*summary/i)).first();
  }

  /**
   * "Next" button inside the open Carbon modal.
   * Advances from upload step → config step → confirm step.
   */
  private get nextButton(): Locator {
    return this.page
      .locator('.cds--modal.is-visible')
      .getByRole('button', { name: /^next$/i })
      .first();
  }

  /**
   * "Create New Summary" final submit button (Step 3 of the modal).
   * Appears after Step 1 (upload) → Step 2 (config/tag) → here.
   */
  private get createSummaryButton(): Locator {
    const modal = this.page.locator('.cds--modal.is-visible');
    return (
      modal.getByRole('button', { name: /create new summary/i })
        .or(modal.getByRole('button', { name: /create summary/i }))
        .or(modal.getByRole('button', { name: /^create$/i }))
        .first()
    );
  }

  /** Submit / Start Summary button inside the open Carbon modal */
  private get submitUploadButton(): Locator {
    const modal = this.page.locator('.cds--modal.is-visible');
    return (
      modal.getByRole('button', { name: /submit|start|analyze|summarize|process|create summary/i })
        .or(modal.getByRole('button').last())
        .first()
    );
  }

  /** Cancel button inside the upload modal (used for cleanup) */
  private get cancelButton(): Locator {
    return this.page.getByRole('button', { name: /cancel|close/i }).first();
  }

  /** The area that lists uploaded videos */
  private get videoListContainer(): Locator {
    return (
      this.page.getByRole('list').filter({ has: this.page.getByText(/chunk|summary/i) })
        .or(this.page.locator('[data-testid="video-list"]'))
        .first()
    );
  }

  /** Individual chunk progress/status indicators */
  private get chunkItems(): Locator {
    return (
      this.page
        .locator('[data-testid="chunk-item"]')
        .or(this.page.locator('.chunk-item, .chunk-card, .chunk-status'))
    );
  }

  /** Processing / in-progress indicator (spinner, progress bar, "processing" label) */
  private get processingIndicator(): Locator {
    return (
      this.page.getByRole('progressbar')
        .or(this.page.getByText(/processing|analyzing|generating/i))
        .or(this.page.locator('[data-testid="processing-status"]'))
        .first()
    );
  }

  /**
   * Final summary text displayed on the main page after processing completes.
   *
   * IMPORTANT: getByLabel(/summary/i) is NOT used here because it matches the
   * Carbon modal container (aria-label="Create New Summary") which is hidden.
   * Instead, target the actual summary content element on the main page.
   */
  private get summaryTextArea(): Locator {
    return (
      this.page.locator('[data-testid="video-summary"]')
        .or(this.page.locator('.summary-text, .summary-output, .summary-content'))
        .or(this.page.locator('[id*="summary"][id!="produceFinalSummaryCheckbox"]').filter({ hasNotText: '' }))
        .first()
    );
  }

  /** Any visible error alert on the page */
  private get errorAlert(): Locator {
    return this.page.getByRole('alert').or(this.page.locator('.error-message, .error-alert'));
  }

  /**
   * "Skip tour" button that appears in the onboarding pop-up on first load.
   * The VSS Summary UI shows a guided tour when first visited.
   * Matches both "Skip tour" and plain "Skip" variants.
   */
  private get skipTourButton(): Locator {
    return (
      this.page.getByRole('button', { name: /skip tour/i })
        .or(this.page.getByRole('button', { name: /^skip$/i }))
        .or(this.page.getByText(/skip tour/i))
        .or(this.page.locator('[data-testid="skip-tour"]'))
        .first()
    );
  }

  /** Success / completion notification */
  private get successNotification(): Locator {
    return (
      this.page
        .getByRole('alert')
        .filter({ hasText: /success|complete|done/i })
        .or(this.page.locator('.success-notification'))
    );
  }

  // ── Recent uploads ───────────────────────────────────────────

  /**
   * "Recent Uploads" tab / option inside the Create New Summary modal.
   * Lets the user pick a previously uploaded video instead of uploading again.
   */
  private get recentUploadsTab(): Locator {
    const modal = this.page.locator('.cds--modal.is-visible');
    return (
      modal.getByRole('tab', { name: /recent.?upload/i })
        .or(modal.getByRole('button', { name: /recent.?upload/i }))
        .or(modal.getByText(/recent.?upload/i))
        .or(modal.locator('[data-testid="recent-uploads-tab"]'))
        .first()
    );
  }

  // ── Audio settings ────────────────────────────

  /**
   * "Audio Settings" accordion / section header inside the config modal.
   * Must be clicked to expand before the audio checkbox is visible.
   */
  private get audioSettingsSection(): Locator {
    const modal = this.page.locator('.cds--modal.is-visible');
    return (
      modal.getByRole('button', { name: /audio settings/i })
        .or(modal.getByText(/audio settings/i))
        .first()
    );
  }

  /**
   * "Include audio transcript summary in final video summary" checkbox.
   * Confirmed id: "useAudioSummaryCheckbox" (hidden until Audio Settings expanded).
   */
  private get audioTranscriptCheckbox(): Locator {
    return this.page.locator('#useAudioSummaryCheckbox, #audiocheckBox').first();
  }

  /**
   * Headphone icon buttons next to chunk cards.
   * The Carbon "headphones" icon has a distinctive path starting with "M25,16V15A9,9".
   * Chunk icons are interactive and carry aria-labelledby (tooltip trigger).
   */
  private get chunkHeadphoneIcons(): Locator {
    return this.page
      .locator('svg[aria-labelledby]')
      .filter({ has: this.page.locator('path[d^="M25,16V15A9,9"]') });
  }

  /**
   * Headphone icon next to the final summary section.
   * Same Carbon headphones path, but rendered with aria-hidden="true".
   */
  private get finalSummaryHeadphoneIcon(): Locator {
    return this.page
      .locator('svg[aria-hidden="true"]')
      .filter({ has: this.page.locator('path[d^="M25,16V15A9,9"]') })
      .first();
  }

  /**
   * Audio transcript popup / dialog that opens after clicking a headphone icon.
   * Confirmed from live app: <dialog aria-label="Audio Transcript — Chunk N">.
   */
  private get audioTranscriptPopup(): Locator {
    return (
      this.page.getByRole('dialog', { name: /audio transcript/i })
        .or(this.page.locator('[data-testid="audio-transcript-popup"]'))
        .or(this.page.getByRole('dialog').filter({ hasText: /transcript/i }))
        .first()
    );
  }

  /**
   * Download button inside the audio transcript popup, scoped to the popup
   * itself so it never matches an unrelated download control elsewhere on the page.
   */
  private get audioTranscriptDownloadButton(): Locator {
    return (
      this.audioTranscriptPopup.getByRole('button', { name: /download/i })
        .or(this.audioTranscriptPopup.locator('[data-testid="download-transcript"]'))
        .or(this.audioTranscriptPopup.locator('button:has(svg[aria-label*="download" i])'))
        .first()
    );
  }

  // ─────────────────────────────────────────────────────────────
  // Navigation
  // ─────────────────────────────────────────────────────────────

  /**
   * Navigate to VSS Summary UI.
   * Defaults to "/" which serves the Summary UI in --summary, --search,
   * and --summary-and-search modes.
   * For --summary --search (Dual UI) use "/summary/".
   */
  async goto(path: string = '/') {
    await this.page.goto(path);
    await this.waitForPageLoad();
    // 3 s delay: lets React hydrate and the Carbon tour button appear
    // before dismissTourIfPresent() tries to find it
    await this.page.waitForTimeout(3000);
    await this.dismissTourIfPresent();
  }

  /**
   * Dismiss the onboarding tour pop-up if it appears.
   * Safe to call at any point – does nothing if the tour is not showing.
   * Called automatically from goto() and again from beforeEach as a safety net
   * for deployments where the pop-up appears with a slight delay.
   */
  async dismissTourIfPresent(timeout: number = 5000): Promise<void> {
    try {
      await this.skipTourButton.waitFor({ state: 'visible', timeout });
      await this.skipTourButton.click();
      await this.skipTourButton.waitFor({ state: 'hidden', timeout: 3000 }).catch(() => {});
    } catch {
      // Tour not present – nothing to do
    }
  }

  // ── Recent uploads ────────────────────────────────────────────

  /**
   * Open the Create New Summary modal and switch to the Recent Uploads tab
   * instead of uploading a new file .
   */
  async openRecentUploadsTab() {
    await this.openUploadDialog();
    await this.recentUploadsTab.waitFor({ state: 'visible', timeout: 10000 });
    await this.recentUploadsTab.click();
    console.log('[DEBUG] Switched to Recent Uploads tab');
  }

  /**
   * Select the first available video from the recent uploads list.
   * Recent uploads render as <video src="/datastore/video-summary/.../source.mp4">.
   * Returns the src of the selected video.
   */
  async selectFirstRecentUpload(): Promise<string> {
    const videoItem = this.page.locator('video[src*="/datastore/video-summary/"]').first();
    await videoItem.waitFor({ state: 'visible', timeout: 10000 });
    const src = (await videoItem.getAttribute('src').catch(() => 'unknown')) || 'unknown';
    // Click the video (or its clickable parent card) to select it
    await videoItem.click();
    console.log(`[DEBUG] Selected recent upload: "${src}"`);
    return src;
  }

  // ── Audio settings ─────────────────────────────

  /**
   * Expand the "Audio Settings" section inside the config modal (Step 2).
   * The audio checkboxes are hidden until this section is expanded.
   */
  async expandAudioSettings() {
    try {
      await this.audioSettingsSection.waitFor({ state: 'visible', timeout: 5000 });
      await this.audioSettingsSection.click();
      console.log('[DEBUG] Audio Settings section expanded');
      // Small wait for animation
      await this.page.waitForTimeout(500);
    } catch (e) {
      console.log(`[DEBUG] Audio Settings section not found or already expanded: ${e}`);
    }
  }

  /**
   * Enable the "Include audio transcript summary in final video summary" checkbox.
   * Expands Audio Settings first if needed.
   */
  async enableAudioTranscript() {
    await this.expandAudioSettings();
    try {
      const checkbox = this.audioTranscriptCheckbox;
      await checkbox.waitFor({ state: 'attached', timeout: 5000 });
      const isChecked = await checkbox.isChecked().catch(() => false);
      if (!isChecked) {
        await checkbox.click();
        console.log('[DEBUG] Audio transcript checkbox enabled');
      } else {
        console.log('[DEBUG] Audio transcript checkbox already enabled');
      }
    } catch (e) {
      console.log(`[DEBUG] Audio transcript checkbox not found: ${e}`);
    }
  }

  /**
   * Returns true if the audio transcript checkbox is checked.
   */
  async isAudioTranscriptChecked(): Promise<boolean> {
    await this.expandAudioSettings();
    return this.audioTranscriptCheckbox.isChecked({ timeout: 5000 }).catch(() => false);
  }

  /**
   * Returns the count of headphone icons visible next to chunk cards.
   */
  async getChunkHeadphoneIconCount(): Promise<number> {
    return this.chunkHeadphoneIcons.count().catch(() => 0);
  }

  /**
   * Returns true if a headphone icon is visible next to the final summary.
   */
  async isFinalSummaryHeadphoneIconVisible(): Promise<boolean> {
    return this.finalSummaryHeadphoneIcon.isVisible({ timeout: 5000 }).catch(() => false);
  }

  /**
   * Click the headphone icon next to a chunk (by index, 0-based).
   * Opens the audio transcript popup. Clicks the icon's clickable parent
   * since the SVG itself may have pointer-events disabled.
   */
  async clickChunkHeadphoneIcon(index: number = 0) {
    const icon = this.chunkHeadphoneIcons.nth(index);
    await icon.waitFor({ state: 'visible', timeout: 10000 });
    try {
      await icon.click();
    } catch {
      // SVG may not be directly clickable – click its parent element
      await icon.locator('xpath=..').click();
    }
    console.log(`[DEBUG] Clicked chunk headphone icon at index ${index}`);
  }

  /**
   * Click the headphone icon next to the final summary.
   */
  async clickFinalSummaryHeadphoneIcon() {
    const icon = this.finalSummaryHeadphoneIcon;
    await icon.waitFor({ state: 'visible', timeout: 10000 });
    try {
      await icon.click();
    } catch {
      await icon.locator('xpath=..').click();
    }
    console.log('[DEBUG] Clicked final summary headphone icon');
  }

  /**
   * Returns true if the audio transcript popup is visible after clicking headphone icon.
   */
  async isAudioTranscriptPopupVisible(): Promise<boolean> {
    return this.audioTranscriptPopup.isVisible({ timeout: 5000 }).catch(() => false);
  }

  /**
   * Returns true if the download button is visible inside the audio transcript popup.
   * Note: as of the current UI build, this popup only shows a Close button and the
   * raw transcript text (SRT format) — no download button is rendered. This check
   * is kept for forward compatibility / regression detection once the feature ships.
   */
  async isDownloadButtonVisible(): Promise<boolean> {
    return this.audioTranscriptDownloadButton.isVisible({ timeout: 5000 }).catch(() => false);
  }

  // ─────────────────────────────────────────────────────────────
  // Page state checks
  // ─────────────────────────────────────────────────────────────

  /** Returns true if the main VSS Summary page has loaded without a critical error */
  async isAppLoaded(): Promise<boolean> {
    try {
      // Allow Carbon tour exit animation to finish, then check visibility
      await this.page.waitForTimeout(1500);
      return await this.uploadButton.isVisible({ timeout: 10000 });
    } catch {
      return false;
    }
  }

  /** Returns true if the upload modal is open (Carbon .cds--modal.is-visible) */
  async isUploadDialogOpen(): Promise<boolean> {
    return this.page
      .locator('.cds--modal.is-visible')
      .isVisible({ timeout: 5000 })
      .catch(() => false);
  }

  /**
   * Debug helper – logs all visible button labels on the current page.
   * Useful for identifying selectors when a click fails.
   */
  async logVisibleButtons(): Promise<void> {
    const buttons = await this.page.getByRole('button').all();
    const labels: string[] = [];
    for (const btn of buttons) {
      const text     = (await btn.textContent().catch(() => '')).trim();
      const aria     = await btn.getAttribute('aria-label').catch(() => '');
      const dataTour = await btn.getAttribute('data-tour').catch(() => '');
      if (text || aria) labels.push(`text="${text}" aria-label="${aria}" data-tour="${dataTour}"`);
    }
    console.log('[DEBUG] Visible buttons on page:', JSON.stringify(labels, null, 2));
  }

  // ─────────────────────────────────────────────────────────────
  // Upload Actions
  // ─────────────────────────────────────────────────────────────

  /** Open the upload dialog by clicking "Create New Summary" */
  async openUploadDialog() {
    await this.logVisibleButtons();
    await this.uploadButton.waitFor({ state: 'visible', timeout: 15000 });
    await this.uploadButton.scrollIntoViewIfNeeded();
    await this.uploadButton.click();
    // Wait for Carbon modal to open (adds .is-visible class)
    await this.page.waitForSelector('.cds--modal.is-visible', { timeout: 10000 });
    // Wait for "Upload New Video" div to appear = modal fully rendered
    await this.uploadNewVideoDiv.waitFor({ state: 'visible', timeout: 10000 });
    console.log('[DEBUG] Create Summary modal opened – Upload New Video div visible');
    await this.logModalInputs();
  }

  /**
   * Debug helper – logs all visible inputs inside the open Carbon modal.
   * Helps identify correct selectors for chunk duration, sample frames, etc.
   */
  async logModalInputs(): Promise<void> {
    const modal = this.page.locator('.cds--modal.is-visible').first();
    const inputs = await modal.locator('input, textarea').all();
    const details: string[] = [];
    for (const el of inputs) {
      const isVisible = await el.isVisible().catch(() => false);
      const tag         = await el.evaluate((n) => n.tagName).catch(() => '');
      const type        = await el.getAttribute('type').catch(() => '');
      const placeholder = await el.getAttribute('placeholder').catch(() => '');
      const ariaLabel   = await el.getAttribute('aria-label').catch(() => '');
      const id          = await el.getAttribute('id').catch(() => '');
      const label       = await el.getAttribute('data-tour').catch(() => '');
      details.push(`[${isVisible ? 'visible' : 'hidden'}] ${tag} type="${type}" placeholder="${placeholder}" aria-label="${ariaLabel}" id="${id}" data-tour="${label}"`);
    }
    const btns = await modal.getByRole('button').all();
    const btnLabels: string[] = [];
    for (const b of btns) {
      const text = (await b.textContent().catch(() => '')).trim();
      const dt   = await b.getAttribute('data-tour').catch(() => '');
      btnLabels.push(`"${text}" data-tour="${dt}"`);
    }
    console.log('[DEBUG] Modal inputs:', JSON.stringify(details, null, 2));
    console.log('[DEBUG] Modal buttons:', JSON.stringify(btnLabels, null, 2));
  }

  /**
   * Upload a video file by intercepting the OS file chooser triggered
   * by the "Upload New Video" div inside the Carbon modal.
   * Same pattern as the VSS Search UI upload flow.
   */
  async setVideoFile(filePath: string) {
    await this.uploadNewVideoDiv.waitFor({ state: 'visible', timeout: 10000 });
    const [fileChooser] = await Promise.all([
      this.page.waitForEvent('filechooser', { timeout: 15000 }),
      this.uploadNewVideoDiv.click(),
    ]);
    await fileChooser.setFiles(filePath);
    console.log(`[DEBUG] Video file set via file chooser: ${filePath}`);
  }

  /** Set the chunk duration field (Step 2 of modal) */
  async setChunkDuration(seconds: number) {
    await this.chunkDurationInput.waitFor({ state: 'visible', timeout: 10000 });
    await this.chunkDurationInput.click({ clickCount: 3 });
    await this.chunkDurationInput.fill(String(seconds));
    console.log(`[DEBUG] Chunk duration set to ${seconds}s`);
  }

  /** Set the sample frames per chunk field (Step 2 of modal) */
  async setSampleFramesPerChunk(frames: number) {
    try {
      await this.sampleFramesInput.waitFor({ state: 'visible', timeout: 5000 });
      await this.sampleFramesInput.click({ clickCount: 3 });
      await this.sampleFramesInput.fill(String(frames));
      console.log(`[DEBUG] Sample frames per chunk set to ${frames}`);
    } catch (e) {
      // Frames input may not be present in this deployment or this step
      console.log(`[DEBUG] Sample frames input not found, skipping. Check [DEBUG] After Next above for available inputs.`);
    }
  }

  /**
   * Add a custom tag on Step 2 of the modal.
   * The tag input is a text field inside the configuration screen.
   */
  async addTag(tag: string) {
    const modal = this.page.locator('.cds--modal.is-visible');
    const tagInput = modal.getByLabel(/tag/i)
      .or(modal.getByPlaceholder(/tag|label|category/i))
      .or(modal.locator('input[type="text"]').first())
      .first();
    try {
      await tagInput.waitFor({ state: 'visible', timeout: 5000 });
      await tagInput.fill(tag);
      await tagInput.press('Enter').catch(() => {});
      console.log(`[DEBUG] Tag "${tag}" added`);
    } catch (e) {
      console.log(`[DEBUG] Tag input not found on step 2: ${e}`);
    }
  }

  /** Click the Next button inside the open Carbon modal */
  async clickNext() {
    console.log('[DEBUG] Before Next – modal state:');
    await this.logModalInputs();
    await this.nextButton.waitFor({ state: 'visible', timeout: 10000 });
    await this.nextButton.click();
    // Short wait for modal to transition to the next step
    await this.page.waitForTimeout(800);
    console.log('[DEBUG] After Next – modal state:');
    await this.logModalInputs();
    console.log('[DEBUG] Clicked Next');
  }

  /** Toggle the "Use Audio in Summary" checkbox to the desired state */
  async setAudioInSummary(enabled: boolean) {
    try {
      const isChecked = await this.audioCheckbox.isChecked();
      if (isChecked !== enabled) {
        await this.audioCheckbox.click();
      }
    } catch {
      // checkbox may not exist in all deployments
    }
  }

  /**
   * Full 3-step upload flow:
   *
   * Step 1 ─ Upload : Open dialog → Upload video → Next
   * Step 2 ─ Config : Add tag + Chunk duration + Frames per chunk → Next
   * Step 3 ─ Create : Click "Create New Summary"
   */
  async uploadVideo(options: VideoUploadOptions) {
    // ── Step 1: Upload ─────────────────────────────────────────────
    await this.openUploadDialog();
    await this.setVideoFile(options.videoFilePath);
    await this.clickNext();               // Step 1 → Step 2

    // ── Step 2: Configure ─────────────────────────────────────────
    if (options.tag) {
      await this.addTag(options.tag);
    }
    if (options.chunkDuration !== undefined) {
      await this.setChunkDuration(options.chunkDuration);
    }
    if (options.sampleFramesPerChunk !== undefined) {
      await this.setSampleFramesPerChunk(options.sampleFramesPerChunk);
    }
    if (options.audioUseInSummary !== undefined) {
      await this.setAudioInSummary(options.audioUseInSummary);
    }
    await this.clickNext();               // Step 2 → Step 3

    // ── Step 3: Create ─────────────────────────────────────────
    console.log('[DEBUG] Looking for Create New Summary button (Step 3)...');
    await this.logModalInputs();
    try {
      await this.createSummaryButton.waitFor({ state: 'visible', timeout: 8000 });
      await this.createSummaryButton.click();
      console.log('[DEBUG] Clicked Create New Summary');
    } catch {
      // Fallback: click last primary button in modal
      const lastBtn = this.page.locator('.cds--modal.is-visible').getByRole('button').last();
      await lastBtn.click();
      console.log('[DEBUG] Clicked Create New Summary (fallback last button)');
    }
  }

  // ─────────────────────────────────────────────────────────────
  // Wait Helpers
  // ─────────────────────────────────────────────────────────────

  /**
   * Wait until the upload is acknowledged (dialog closes or video appears in list).
   */
  async waitForUploadAcknowledged(timeout: number = 30000) {
    await Promise.race([
      // Dialog dismissed = upload submitted
      this.page.getByRole('dialog').waitFor({ state: 'hidden', timeout }),
      // OR success banner appears
      this.successNotification.waitFor({ timeout }),
      // OR video entry appears in list
      this.videoListContainer.waitFor({ timeout }),
    ]);
  }

  /**
   * Wait for chunk processing to start — at least one chunk indicator must appear.
   */
  async waitForChunksToAppear(timeout: number = 60000) {
    await this.page.waitForFunction(
      () => {
        const keywords = ['chunk', 'progress', 'processing'];
        const text = document.body.innerText.toLowerCase();
        return keywords.some((k) => text.includes(k));
      },
      { timeout }
    );
  }

  /**
   * Wait for the final summary to appear on the page.
   * Specifically looks for FINAL summary content, not chunk-level status text
   * like "Video Chunks Summary: Completed" which appears earlier.
   */
  async waitForSummary(timeout: number = 120000) {
    await this.page.waitForFunction(
      () => {
        const bodyText = document.body.innerText;
        // Match "Final Summary" heading or summary text section headings used by VSS
        // Do NOT match "Video Chunks Summary: Completed" which is chunk status
        if (/\bfinal summary\b/i.test(bodyText)) return true;
        if (/summary generation.*complet/i.test(bodyText)) return true;
        // Look for a paragraph/div with substantial text (>100 chars) that is not a button
        const candidates = Array.from(
          document.querySelectorAll('p, [class*="summary-text"], [class*="summary-content"], [id*="summaryText"], textarea')
        );
        return candidates.some((el) => (el as HTMLElement).innerText?.trim().length > 100);
      },
      { timeout }
    ).catch(() => {
      // If none of the above match, fall through to isSummaryGenerated check
      console.log('[DEBUG] waitForSummary: no definitive summary pattern found within timeout');
    });
  }

  /**
   * Wait for all processing (chunks + summary) to finish.
   * Waits until "processing" / spinner is gone.
   */
  async waitForProcessingComplete(timeout: number = 300000) {
    // First, wait for spinner/progress bar to appear so we know it started
    try {
      await this.processingIndicator.waitFor({ timeout: 30000 });
    } catch {
      // Processing may have been fast enough to skip this
    }

    // Then wait for it to disappear
    try {
      await this.processingIndicator.waitFor({ state: 'hidden', timeout });
    } catch {
      // Already gone; continue
    }
  }

  // ─────────────────────────────────────────────────────────────
  // Assertions / Status Checks
  // ─────────────────────────────────────────────────────────────

  /** Returns true if any chunk items or chunk status indicators are visible on the page */
  async areChunksVisible(): Promise<boolean> {
    // Check dedicated chunk item selectors
    const count = await this.chunkItems.count();
    if (count > 0) return true;
    // Check page text for chunk-related keywords including VSS button labels
    const text = await this.page.innerText('body').catch(() => '');
    return /chunk|segment|Video Chunks Summary/i.test(text);
  }

  /** Returns number of visible chunk items */
  async getChunkCount(): Promise<number> {
    return this.chunkItems.count();
  }

  /** Returns true if the final summary has been generated */
  async isSummaryGenerated(): Promise<boolean> {
    // Check 1: dedicated summary element locator
    try {
      const text = await this.summaryTextArea.innerText();
      if (text.trim().length > 20) return true;
    } catch { /* continue to fallback */ }

    // Check 2: page-level text search for final summary patterns
    const pageText = await this.page.innerText('body').catch(() => '');
    if (/\bfinal summary\b/i.test(pageText)) return true;
    if (/summary generation.*complet/i.test(pageText)) return true;

    // Check 3: any paragraph/div with substantial text
    const hasSummaryText = await this.page.evaluate(() => {
      const candidates = Array.from(
        document.querySelectorAll('p, textarea, [class*="summary-text"], [class*="summary-content"]')
      );
      return candidates.some((el) => (el as HTMLElement).innerText?.trim().length > 100);
    }).catch(() => false);

    return hasSummaryText;
  }

  /** Returns the summary text, or empty string if not yet generated */
  async getSummaryText(): Promise<string> {
    // Try locator first
    try {
      const text = (await this.summaryTextArea.innerText()).trim();
      if (text.length > 20) return text;
    } catch { /* fall through */ }

    // Fallback: extract longest paragraph/div text from the page
    // (summary is typically the longest content block)
    const text = await this.page.evaluate(() => {
      const candidates = Array.from(
        document.querySelectorAll('p, textarea, [class*="summary-text"], [class*="summary-content"]')
      );
      const texts = candidates
        .map((el) => (el as HTMLElement).innerText?.trim() || '')
        .filter((t) => t.length > 100);
      return texts.sort((a, b) => b.length - a.length)[0] || '';
    }).catch(() => '');

    return text;
  }

  /** Returns true if any error alert is shown */
  async hasError(): Promise<boolean> {
    try {
      return await this.errorAlert.isVisible({ timeout: 3000 });
    } catch {
      return false;
    }
  }

  /** Returns the error message text if an error is displayed */
  async getErrorMessage(): Promise<string> {
    try {
      return (await this.errorAlert.first().innerText()).trim();
    } catch {
      return '';
    }
  }

  /**
   * Collect full video status at the end of a test for assertion reporting.
   */
  async collectStatus(): Promise<VideoStatus> {
    return {
      isUploaded: await this.videoListContainer.isVisible().catch(() => false),
      chunksVisible: await this.areChunksVisible(),
      chunkCount: await this.getChunkCount(),
      summaryGenerated: await this.isSummaryGenerated(),
      summaryText: await this.getSummaryText(),
      hasError: await this.hasError(),
      errorMessage: await this.getErrorMessage(),
    };
  }
}
