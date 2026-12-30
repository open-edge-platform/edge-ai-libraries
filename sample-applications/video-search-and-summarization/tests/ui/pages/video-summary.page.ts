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

  private get uploadNewVideoDiv(): Locator {
    return this.page.getByRole('dialog').getByRole('button', { name: 'Upload an MP4 video', exact: true });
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
    return this.page.getByRole('dialog').getByRole('switch', { name: 'Transcribe audio', exact: true });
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
    return this.page.getByRole('dialog').getByRole('button', { name: 'Start summary', exact: true });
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
    return this.page.locator('.chunks-container .chunk');
  }

  private get summaryTextArea(): Locator {
    return this.page.locator('section', { has: this.page.getByRole('heading', { name: 'Summary', exact: true }) })
      .filter({ has: this.page.locator('button[data-tooltip="Download Summary"]') })
      .locator('xpath=following-sibling::div[1]');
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
  private get recentUploads(): Locator {
    return this.page.getByRole('dialog').getByRole('region', { name: 'Or pick a recent upload' });
  }

  // ── Audio settings ────────────────────────────

  /**
   * "Audio Settings" accordion / section header inside the config modal.
   * Must be clicked to expand before the audio checkbox is visible.
   */
  private get audioSettingsSection(): Locator {
    return this.page.getByRole('dialog').getByRole('button', { name: 'Audio', exact: true });
  }

  /**
   * "Include audio transcript summary in final video summary" checkbox.
   * Confirmed id: "useAudioSummaryCheckbox" (hidden until Audio Settings expanded).
   */
  private get audioTranscriptCheckbox(): Locator {
    return this.page.getByRole('dialog').getByRole('switch', { name: 'Use full transcript for audio summary' });
  }

  private get chunkHeadphoneIcons(): Locator {
    return this.chunkItems.getByRole('button', { name: 'Show Audio Transcript', exact: true });
  }

  private get finalSummaryHeadphoneIcon(): Locator {
    return this.page.locator('button[data-tooltip="View Audio Transcript Summary"]');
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
   * Open the New summary dialog and wait for its recent uploads section.
   */
  async openRecentUploads() {
    await this.openUploadDialog();
    await expect(this.recentUploads).toBeVisible();
  }

  /**
   * Select the first available video from the recent uploads list.
   * Returns the selected video card text.
   */
  async selectFirstRecentUpload(): Promise<string> {
    const videoItem = this.recentUploads.locator('button[data-video-id]').first();
    await videoItem.click();
    await expect(videoItem).toHaveAttribute('aria-pressed', 'true');
    return (await videoItem.innerText()).trim();
  }

  // ── Audio settings ─────────────────────────────

  /**
   * Expand the "Audio Settings" section inside the config modal (Step 2).
   * The audio checkboxes are hidden until this section is expanded.
   */
  async expandAudioSettings() {
    if (await this.audioSettingsSection.getAttribute('aria-expanded') !== 'true') {
      await this.audioSettingsSection.click();
    }
  }

  /**
   * Enable the "Include audio transcript summary in final video summary" checkbox.
   * Expands Audio Settings first if needed.
   */
  async enableAudioTranscript() {
    await this.setAudioInSummary(true);
    await this.audioTranscriptCheckbox.check();
  }

  /**
   * Returns true if the audio transcript checkbox is checked.
   */
  async isAudioTranscriptChecked(): Promise<boolean> {
    await this.expandAudioSettings();
    return this.audioTranscriptCheckbox.isChecked();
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

  async clickChunkHeadphoneIcon(index: number = 0) {
    await this.chunkHeadphoneIcons.nth(index).click();
  }

  /**
   * Click the headphone icon next to the final summary.
   */
  async clickFinalSummaryHeadphoneIcon() {
    await this.finalSummaryHeadphoneIcon.click();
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
    // Wait for the upload picker to become available.
    await this.uploadNewVideoDiv.waitFor({ state: 'visible', timeout: 10000 });
    console.log('[DEBUG] New summary dialog opened');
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
   * by the MP4 drop zone in the dialog.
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
    const sampling = this.page.getByRole('dialog').getByRole('button', { name: 'Sampling & ingestion', exact: true });
    if (await sampling.getAttribute('aria-expanded') !== 'true') {
      await sampling.click();
    }
    await this.chunkDurationInput.waitFor({ state: 'visible', timeout: 10000 });
    await this.chunkDurationInput.click({ clickCount: 3 });
    await this.chunkDurationInput.fill(String(seconds));
    console.log(`[DEBUG] Chunk duration set to ${seconds}s`);
  }

  /** Set the sample frames per chunk field (Step 2 of modal) */
  async setSampleFramesPerChunk(frames: number) {
    await this.sampleFramesInput.fill(String(frames));
  }

  /**
   * Add a custom tag on Step 2 of the modal.
   * The tag input is a text field inside the configuration screen.
   */
  async addTag(tag: string) {
    const tagInput = this.page.locator('.cds--modal.is-visible #videoTags');
    await tagInput.waitFor({ state: 'visible', timeout: 5000 });
    await tagInput.fill(tag);
    console.log(`[DEBUG] Tag "${tag}" added`);
  }

  /** Whether the step-1 "Next" button is disabled. Throws if the button is not found. */
  async isNextButtonDisabled(): Promise<boolean> {
    await this.nextButton.waitFor({ state: 'visible', timeout: 10000 });
    return this.nextButton.isDisabled();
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
    await this.expandAudioSettings();
    await this.audioCheckbox.setChecked(enabled);
  }

  async startSummary(timeout: number) {
    const dialog = this.page.getByRole('dialog', { name: 'New summary', exact: true });
    await this.createSummaryButton.click();
    await expect(dialog).toBeHidden({ timeout });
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

    await this.startSummary(30000);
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

  async waitForChunksToAppear(timeout: number) {
    await expect(this.chunkItems.first()).toBeVisible({ timeout });
  }

  async waitForSummary(timeout: number) {
    await expect(this.summaryTextArea).toHaveText(/\S/, { timeout });
  }

  async areChunksVisible(): Promise<boolean> {
    return this.chunkItems.first().isVisible();
  }

  async getChunkCount(): Promise<number> {
    return this.chunkItems.count();
  }

  async isSummaryGenerated(): Promise<boolean> {
    return (await this.getSummaryText()).length > 0;
  }

  async getSummaryText(): Promise<string> {
    return (await this.summaryTextArea.isVisible()) ? (await this.summaryTextArea.innerText()).trim() : '';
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
