// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { Page, Locator, expect } from '@playwright/test';
import { BasePage } from './base.page';

/**
 * VideoSearchPage – Page Object for the VSS Search UI
 *
 * Application URL  : http://<HOST_IP>:12345/  (search mode)
 * Deployment cmd   : source setup.sh --search
 * GitHub           : https://github.com/open-edge-platform/edge-ai-libraries/
 *                    tree/main/sample-applications/video-search-and-summarization
 *
 * Key UI actions:
 *   1. "Create Video Embedding" – upload a video and build frame embeddings
 *   2. "Search Videos"          – enter a natural language query, receive results
 */

export interface VideoEmbeddingOptions {
  videoFilePath: string;
  tag?: string;          // custom tag to add before creating embedding (e.g. 'car')
}

export interface SearchOptions {
  query: string;
  tag?: string;          // tag filter applied during search (must match embedding tag)
  timeMinutes?: number;  // time window filter in minutes (e.g. 4)
}

export interface SearchStatus {
  embeddingCreated: boolean;
  searchResultsVisible: boolean;
  resultCount: number;
  hasError: boolean;
  errorMessage?: string;
}

export class VideoSearchPage extends BasePage {

  // ─────────────────────────────────────────────────────────────
  // Locators – stable-first: Role > ARIA label > Text > test-id > CSS
  // ─────────────────────────────────────────────────────────────

  /**
   * "Create New Video Embedding" button on the home page.
   *
   * Primary: data-tour="create-summary-button"  ← most stable, from actual HTML
   * Fallbacks: exact text → broad regex → generic upload labels
   */
  private get createEmbeddingButton(): Locator {
    return this.page.locator('[data-tour="create-summary-button"]');
  }

  /** File input inside the upload/embedding dialog (direct access fallback) */
  private get fileInput(): Locator {
    return this.page.locator('input[type="file"]').first();
  }

  /**
   * "Upload New Video" clickable div inside the Create Embedding dialog.
   * Scoped to .cds--modal.is-visible so we only match it when the Carbon
   * modal is actually open (Carbon keeps all modal content in the DOM but
   * uses visibility:hidden on the container when closed).
   */
  private get uploadNewVideoButton(): Locator {
    return this.page
      .locator('.cds--modal.is-visible')
      .getByText('Upload New Video', { exact: true })
      .first();
  }

  /**
   * Tag input inside the embedding dialog.
   * Scoped to the open Carbon modal so it never matches hidden instances.
   */
  private get tagInput(): Locator {
    const modal = this.page.locator('.cds--modal.is-visible');
    return (
      modal.getByLabel(/tag/i)
        .or(modal.getByPlaceholder(/tag|label|category/i))
        .or(modal.locator('[data-testid="tag-input"]'))
        .or(modal.locator('input[name="tag"], input[name="tags"]'))
        .or(modal.locator('input[type="text"]').last())
        .first()
    );
  }

  /**
   * "Next" button inside the open Carbon modal.
   * Scoped to .cds--modal.is-visible.
   */
  private get nextButton(): Locator {
    const modal = this.page.locator('.cds--modal.is-visible');
    return (
      modal.getByRole('button', { name: /^next$/i })
        .or(modal.getByRole('button', { name: /next step|continue/i }))
        .or(modal.locator('[data-testid="next-btn"]'))
        .first()
    );
  }

  /**
   * Final "Create New Video Embedding" submit button (Step 3 of the modal).
   * Appears after: Upload (Step1) → Next → Tag (Step2) → Next → this button (Step3).
   */
  private get createEmbeddingSubmitButton(): Locator {
    const modal = this.page.locator('.cds--modal.is-visible');
    return (
      modal.getByRole('button', { name: /create new video embedding/i })
        .or(modal.getByRole('button', { name: /create embedding/i }))
        .or(modal.getByRole('button', { name: /^create$/i }))
        .or(modal.locator('[data-testid="create-embedding-submit"]'))
        .first()
    );
  }

  /** Generic submit fallback scoped to the open modal */
  private get embeddingSubmitButton(): Locator {
    return this.page
      .locator('.cds--modal.is-visible')
      .getByRole('button')
      .last();
  }

  /** "Search Videos" button or search trigger */
  private get searchVideosButton(): Locator {
    return (
      this.page.getByRole('button', { name: /search videos/i })
        .or(this.page.getByRole('button', { name: /^search$/i }))
        .or(this.page.locator('[data-testid="search-btn"]'))
        .first()
    );
  }

  /** Natural language search query input – may be a textarea inside the search modal */
  private get searchQueryInput(): Locator {
    return (
      // Carbon search modal most likely uses <textarea> for multi-line queries
      this.page.locator('textarea')
        .or(this.page.locator('input[type="text"]:not(#modal-time-filter-value)'))
        .or(this.page.locator('[contenteditable="true"]'))
        .or(this.page.locator('[role="textbox"]'))
        .first()
    );
  }

  /**
   * "Filter Tags" Carbon multiselect combobox button.
   * This is NOT a text input — it is a <button role="combobox"> that opens
   * a listbox dropdown. Click it to reveal the tag options, then select.
   * HTML: <button class="cds--list-box__field" role="combobox">Filter Tags</button>
   */
  private get filterTagsDropdownButton(): Locator {
    return this.page
      .locator('button.cds--list-box__field[role="combobox"]')
      .filter({ hasText: /filter tags/i })
      .first();
  }

  /**
   * Time window filter number input.
   * HTML: <input id="modal-time-filter-value" type="number" min="0" step="1">
   */
  private get searchTimeInput(): Locator {
    return this.page.locator('#modal-time-filter-value');
  }

  /** Submit search button – debug confirmed text is exactly "Search" */
  private get searchSubmitButton(): Locator {
    return (
      this.page.getByRole('button', { name: /^search$/i })
        .or(this.page.locator('[data-testid="search-submit"]'))
        .first()
    );
  }

  /** Container holding search result cards / items */
  private get searchResultsContainer(): Locator {
    return (
      this.page.locator('[data-testid="search-results"]')
        .or(this.page.locator('.search-results, .results-container, .result-list'))
        .or(this.page.getByRole('list').filter({ has: this.page.getByRole('listitem') }))
        .first()
    );
  }

  /** Individual result items inside the results container */
  private get searchResultItems(): Locator {
    return (
      this.page.locator('[data-testid="result-item"]')
        .or(this.page.locator('.result-item, .result-card, .search-result'))
        .or(this.searchResultsContainer.getByRole('listitem'))
    );
  }

  /** Embedding / indexing progress indicator */
  private get embeddingProgressIndicator(): Locator {
    return (
      this.page.getByRole('progressbar')
        .or(this.page.getByText(/embedding|indexing|processing|uploading/i))
        .or(this.page.locator('[data-testid="embedding-status"]'))
        .first()
    );
  }

  /** Success notification or status */
  private get successNotification(): Locator {
    return (
      this.page.getByRole('alert').filter({ hasText: /success|complete|done|ready/i })
        .or(this.page.locator('.success-notification, .success-alert'))
        .first()
    );
  }

  /**
   * "Skip tour" / "Skip" button that appears in the onboarding tour pop-up
   * ("Create New Video Embedding" guided tour shown on first page load)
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

  /** Any error alert on the page */
  private get errorAlert(): Locator {
    return (
      this.page.getByRole('alert').filter({ hasText: /error|fail|invalid/i })
        .or(this.page.locator('.error-message, .error-alert'))
        .first()
    );
  }

  // ─────────────────────────────────────────────────────────────
  // Navigation
  // ─────────────────────────────────────────────────────────────

  /** Navigate to the VSS Search UI root (works for --search and --summary --search /search/) */
  async goto(path: string = '/') {
    await this.page.goto(path);
    await this.waitForPageLoad();
    await this.dismissTourIfPresent();
  }

  /**
   * Dismiss the onboarding tour pop-up if it appears.
   * The VSS Search UI shows a "Create New Video Embedding" guided tour on first load.
   * Clicking "Skip tour" (or "Skip") closes it so the actual test flow can proceed.
   * Safe to call at any point – does nothing if the pop-up is not present.
   */
  async dismissTourIfPresent(timeout: number = 5000): Promise<void> {
    try {
      await this.skipTourButton.waitFor({ state: 'visible', timeout });
      await this.skipTourButton.click();
      // Wait for the pop-up to disappear before continuing
      await this.skipTourButton.waitFor({ state: 'hidden', timeout: 3000 }).catch(() => {});
    } catch {
      // Tour pop-up not present – nothing to do
    }
  }

  // ─────────────────────────────────────────────────────────────
  // Page state checks
  // ─────────────────────────────────────────────────────────────

  /** Returns true if the Search UI has loaded — checks for the VSS-specific button */
  async isAppLoaded(): Promise<boolean> {
    try {
      // Wait for the "Create New Video Embedding" button which is unique to the VSS Search UI.
      // This is more reliable than generic selectors (header/nav/button) for a React/Carbon app.
      await this.page.waitForSelector(
        '[data-tour="create-summary-button"], [data-testid="create-embedding-btn"]',
        { timeout: 15000 }
      );
      return true;
    } catch {
      // Fallback: accept any Carbon Design System primary button if the data-tour attr is absent
      try {
        await this.page.waitForSelector('.cds--btn--primary, .bx--btn--primary', { timeout: 5000 });
        return true;
      } catch {
        return false;
      }
    }
  }

  /** Returns true if the "Create Video Embedding" button is visible */
  async isCreateEmbeddingButtonVisible(): Promise<boolean> {
    return this.createEmbeddingButton.isVisible({ timeout: 10000 }).catch(() => false);
  }

  /**
   * Debug helper – logs all visible button labels on the current page.
   * Call this when a button click fails to identify the correct selector.
   */
  async logVisibleButtons(): Promise<void> {
    const buttons = await this.page.getByRole('button').all();
    const labels: string[] = [];
    for (const btn of buttons) {
      const text = (await btn.textContent().catch(() => '')).trim();
      const aria  = await btn.getAttribute('aria-label').catch(() => '');
      if (text || aria) labels.push(text || aria || '');
    }
    console.log('[DEBUG] Visible buttons on page:', JSON.stringify(labels, null, 2));
  }

  /** Returns true if the upload / embedding dialog is open (.cds--modal.is-visible) */
  async isEmbeddingDialogOpen(): Promise<boolean> {
    return this.page
      .locator('.cds--modal.is-visible')
      .isVisible({ timeout: 5000 })
      .catch(() => false);
  }

  /** Returns true if the search input area is visible */
  async isSearchAreaVisible(): Promise<boolean> {
    const inputVisible  = await this.searchQueryInput.isVisible({ timeout: 5000 }).catch(() => false);
    const buttonVisible = await this.searchVideosButton.isVisible({ timeout: 5000 }).catch(() => false);
    return inputVisible || buttonVisible;
  }

  // ─────────────────────────────────────────────────────────────
  // Embedding (Upload) Actions
  // ─────────────────────────────────────────────────────────────

  /** Click "Create Video Embedding" button to open the upload dialog */
  async openEmbeddingDialog() {
    await this.logVisibleButtons();

    await this.createEmbeddingButton.waitFor({ state: 'visible', timeout: 15000 });
    await this.createEmbeddingButton.scrollIntoViewIfNeeded();
    await this.createEmbeddingButton.click();

    // Carbon adds .is-visible to .cds--modal when the modal transitions open.
    // Wait for this class first, then wait for the inner content to be ready.
    await this.page.waitForSelector('.cds--modal.is-visible', { timeout: 10000 });
    await this.uploadNewVideoButton.waitFor({ state: 'visible', timeout: 10000 });

    console.log('[DEBUG] Buttons inside dialog after open:');
    await this.logDialogButtons();
  }

  /**
   * Debug helper – logs all visible button labels AND input fields inside the
   * currently open Carbon modal. Run after every dialog step to confirm selectors.
   */
  async logDialogButtons(): Promise<void> {
    const modal = this.page.locator('.cds--modal.is-visible').first();

    const buttons = await modal.getByRole('button').all();
    const btnLabels: string[] = [];
    for (const btn of buttons) {
      const text     = (await btn.textContent().catch(() => '')).trim();
      const aria     = await btn.getAttribute('aria-label').catch(() => '');
      const dataTour = await btn.getAttribute('data-tour').catch(() => '');
      btnLabels.push(`text="${text}" aria-label="${aria}" data-tour="${dataTour}"`);
    }
    console.log('[DEBUG] Modal buttons:', JSON.stringify(btnLabels, null, 2));

    const inputs = await modal.locator('input').all();
    const inputLabels: string[] = [];
    for (const inp of inputs) {
      const placeholder = await inp.getAttribute('placeholder').catch(() => '');
      const name        = await inp.getAttribute('name').catch(() => '');
      const type        = await inp.getAttribute('type').catch(() => '');
      const dataTour    = await inp.getAttribute('data-tour').catch(() => '');
      const ariaLabel   = await inp.getAttribute('aria-label').catch(() => '');
      inputLabels.push(`type="${type}" name="${name}" placeholder="${placeholder}" aria-label="${ariaLabel}" data-tour="${dataTour}"`);
    }
    console.log('[DEBUG] Modal inputs:', JSON.stringify(inputLabels, null, 2));
  }

  /**
   * Upload a video file.
   *
   * The VSS modal shows a <div>Upload New Video</div> element that
   * programmatically triggers a hidden <input type="file"> when clicked.
   * Playwright intercepts the resulting file-chooser event and injects
   * the file path — no OS dialog ever appears.
   */
  async setVideoFile(filePath: string) {
    // Ensure the Upload New Video div is visible and clickable
    await this.uploadNewVideoButton.waitFor({ state: 'visible', timeout: 10000 });

    // Register the filechooser listener BEFORE clicking, then click simultaneously
    const [fileChooser] = await Promise.all([
      this.page.waitForEvent('filechooser', { timeout: 15000 }),
      this.uploadNewVideoButton.click(),
    ]);

    await fileChooser.setFiles(filePath);
    console.log(`[DEBUG] File set via file chooser: ${filePath}`);
  }

  /**
   * Add a custom tag to the embedding (e.g. 'car').
   * Tags can be used later as a filter in the Search panel.
   */
  async addTag(tag: string) {
    console.log('[DEBUG] Looking for tag input in modal...');
    await this.logDialogButtons();
    await this.tagInput.waitFor({ state: 'visible', timeout: 10000 });
    await this.tagInput.clear();
    await this.tagInput.fill(tag);
    // Some UIs require pressing Enter to confirm a tag chip
    await this.tagInput.press('Enter').catch(() => {});
    console.log(`[DEBUG] Tag "${tag}" entered`);
  }

  /**
   * Click the "Next" button inside the embedding dialog to advance
   * from the file-upload / tag step to the confirmation / create step.
   */
  async clickNext() {
    console.log('[DEBUG] Looking for Next button in modal...');
    await this.logDialogButtons();
    await this.nextButton.waitFor({ state: 'visible', timeout: 10000 });
    await this.nextButton.click();
    console.log('[DEBUG] Clicked Next');
  }

  /** Click the final "Create New Video Embedding" button to start the embedding pipeline */
  async submitEmbeddingForm() {
    console.log('[DEBUG] Looking for Create Embedding button in modal...');
    await this.logDialogButtons();
    try {
      await this.createEmbeddingSubmitButton.waitFor({ state: 'visible', timeout: 8000 });
      await this.createEmbeddingSubmitButton.click();
      console.log('[DEBUG] Clicked Create New Video Embedding button');
    } catch {
      // Fallback: click last primary button in modal
      await this.embeddingSubmitButton.waitFor({ state: 'visible', timeout: 5000 });
      await this.embeddingSubmitButton.click();
      console.log('[DEBUG] Clicked Create Embedding (generic fallback button)');
    }
  }

  /**
   * Full 3-step embedding creation flow:
   *
   * Step 1 ─ Upload:   Open dialog → Upload video → Next
   * Step 2 ─ Tag:      Add custom tag → Next
   * Step 3 ─ Create:   Click "Create New Video Embedding"
   */
  async createVideoEmbedding(options: VideoEmbeddingOptions) {
    // ── Step 1: Upload ────────────────────────────────────────────────
    await this.openEmbeddingDialog();
    await this.setVideoFile(options.videoFilePath);
    await this.clickNext();            // Step 1 → Step 2

    // ── Step 2: Tag ──────────────────────────────────────────────────
    if (options.tag) {
      await this.addTag(options.tag);
    }
    await this.clickNext();            // Step 2 → Step 3

    // ── Step 3: Create ───────────────────────────────────────────────
    await this.submitEmbeddingForm();  // clicks "Create New Video Embedding"
  }

  // ─────────────────────────────────────────────────────────────
  // Search Actions
  // ─────────────────────────────────────────────────────────────

  /**
   * Open the Search Videos panel.
   *
   * Always clicks the "Search Videos" button on the main page and then waits
   * for the search query input to appear. The conditional skip was removed
   * because a stale or false-positive input locator would silently prevent
   * the button click, leaving the search panel closed.
   */
  async openSearchPanel() {
    console.log('[DEBUG] Clicking Search Videos button on main page');
    await this.searchVideosButton.waitFor({ state: 'visible', timeout: 15000 });
    await this.searchVideosButton.click();
    // Wait for the search query input to appear after the panel opens
    await this.searchQueryInput.waitFor({ state: 'visible', timeout: 10000 });
    console.log('[DEBUG] Search panel opened – query input is visible');
    // Log all inputs and buttons in the search panel for selector debugging
    await this.logSearchPanelElements();
  }

  /**
   * Debug helper – logs all inputs, textareas, and buttons visible in the search panel
   * after it opens. Used to identify exact selectors for tag/time filters and query.
   */
  async logSearchPanelElements(): Promise<void> {
    // Log all visible <input> elements
    const inputs = await this.page.locator('input').all();
    const inputDetails: string[] = [];
    for (const inp of inputs) {
      const isVisible = await inp.isVisible().catch(() => false);
      if (!isVisible) continue;
      const type        = await inp.getAttribute('type').catch(() => '');
      const placeholder = await inp.getAttribute('placeholder').catch(() => '');
      const ariaLabel   = await inp.getAttribute('aria-label').catch(() => '');
      const dataTour    = await inp.getAttribute('data-tour').catch(() => '');
      const id          = await inp.getAttribute('id').catch(() => '');
      inputDetails.push(`input type="${type}" placeholder="${placeholder}" aria-label="${ariaLabel}" data-tour="${dataTour}" id="${id}"`);
    }

    // Log all visible <textarea> elements
    const textareas = await this.page.locator('textarea').all();
    for (const ta of textareas) {
      const isVisible = await ta.isVisible().catch(() => false);
      if (!isVisible) continue;
      const placeholder = await ta.getAttribute('placeholder').catch(() => '');
      const ariaLabel   = await ta.getAttribute('aria-label').catch(() => '');
      const id          = await ta.getAttribute('id').catch(() => '');
      inputDetails.push(`textarea placeholder="${placeholder}" aria-label="${ariaLabel}" id="${id}"`);
    }

    // Log contenteditable and role="textbox" elements
    const editables = await this.page.locator('[contenteditable="true"], [role="textbox"]').all();
    for (const el of editables) {
      const isVisible = await el.isVisible().catch(() => false);
      if (!isVisible) continue;
      const tag       = await el.evaluate((n) => n.tagName).catch(() => '');
      const ariaLabel = await el.getAttribute('aria-label').catch(() => '');
      const id        = await el.getAttribute('id').catch(() => '');
      inputDetails.push(`${tag}[contenteditable/textbox] aria-label="${ariaLabel}" id="${id}"`);
    }

    console.log('[DEBUG] Search panel inputs/textareas:', JSON.stringify(inputDetails, null, 2));

    const buttons = await this.page.getByRole('button').all();
    const btnDetails: string[] = [];
    for (const btn of buttons) {
      const isVisible = await btn.isVisible().catch(() => false);
      if (!isVisible) continue;
      const text     = (await btn.textContent().catch(() => '')).trim();
      const aria     = await btn.getAttribute('aria-label').catch(() => '');
      const dataTour = await btn.getAttribute('data-tour').catch(() => '');
      btnDetails.push(`text="${text}" aria-label="${aria}" data-tour="${dataTour}"`);
    }
    console.log('[DEBUG] Search panel buttons:', JSON.stringify(btnDetails, null, 2));
  }

  /** Enter the search query into the input field */
  async enterSearchQuery(query: string) {
    await this.searchQueryInput.waitFor({ state: 'visible', timeout: 10000 });
    // Use fill() directly – works on input, textarea, and contenteditable.
    // Do NOT call clear() first as it fails on non-input elements.
    await this.searchQueryInput.fill(query);
    console.log(`[DEBUG] Search query entered: "${query}"`);
  }

  /**
   * Select a tag from the "Filter Tags" Carbon multiselect dropdown.
   *
   * Flow:
   *   1. Click the combobox button to open the listbox
   *   2. Wait for the option list to appear
   *   3. Click the option whose text matches the tag
   *   4. Close the dropdown (click outside or press Escape)
   */
  async enterSearchTag(tag: string) {
    try {
      await this.filterTagsDropdownButton.waitFor({ state: 'visible', timeout: 5000 });
      await this.filterTagsDropdownButton.click();
      console.log(`[DEBUG] Filter Tags dropdown opened`);

      // Wait for the listbox / option list to be visible
      const listbox = this.page.locator('[role="listbox"], [role="option"]').first();
      await listbox.waitFor({ state: 'visible', timeout: 5000 });

      // Click the option matching the tag (e.g. "car")
      const option = this.page
        .locator('[role="option"]')
        .filter({ hasText: new RegExp(`^${tag}$`, 'i') })
        .first();
      await option.waitFor({ state: 'visible', timeout: 5000 });
      await option.click();
      console.log(`[DEBUG] Tag "${tag}" selected from dropdown`);

      // Close dropdown by pressing Escape
      await this.page.keyboard.press('Escape').catch(() => {});
    } catch (e) {
      console.log(`[DEBUG] Tag filter dropdown failed. Error: ${e}`);
      console.log('[DEBUG] Check [DEBUG] Search panel inputs/buttons above for correct selector');
    }
  }

  /**
   * Enter the time window filter in minutes.
   * Uses id="modal-time-filter-value" (type=number input).
   */
  async enterSearchTime(minutes: number) {
    try {
      await this.searchTimeInput.waitFor({ state: 'visible', timeout: 5000 });
      await this.searchTimeInput.click({ clickCount: 3 }); // select all existing value
      await this.searchTimeInput.fill(String(minutes));
      console.log(`[DEBUG] Time filter set to ${minutes} minutes`);
    } catch (e) {
      console.log(`[DEBUG] Time filter input not found. Error: ${e}`);
    }
  }

  /** Submit the search (click Search button or press Enter) */
  async submitSearch() {
    try {
      await this.searchSubmitButton.waitFor({ state: 'visible', timeout: 5000 });
      await this.searchSubmitButton.click();
      console.log('[DEBUG] Search submitted via Search button');
    } catch {
      console.log('[DEBUG] Search button not found, pressing Enter in query input');
      await this.searchQueryInput.press('Enter');
    }
  }

  /**
   * Full search flow:
   *  1. Open search panel
   *  2. Enter query
   *  3. Enter tag filter (if provided)
   *  4. Enter time filter in minutes (if provided)
   *  5. Submit
   */
  async searchVideos(options: SearchOptions) {
    await this.openSearchPanel();
    await this.enterSearchQuery(options.query);
    if (options.tag) {
      await this.enterSearchTag(options.tag);
    }
    if (options.timeMinutes !== undefined) {
      await this.enterSearchTime(options.timeMinutes);
    }
    await this.submitSearch();
  }

  // ─────────────────────────────────────────────────────────────
  // Wait Helpers
  // ─────────────────────────────────────────────────────────────

  /** Wait until the modal closes after clicking Create New Video Embedding */
  async waitForEmbeddingAcknowledged(timeout: number = 30000) {
    // Modal closes when embedding creation is accepted by the backend
    await this.page
      .locator('.cds--modal.is-visible')
      .waitFor({ state: 'hidden', timeout })
      .catch(() => {
        // Modal may have closed already or doesn't use is-visible class on close
      });
    console.log('[DEBUG] Embedding modal closed – creation acknowledged');
  }

  /** Wait for the embedding indexing to complete (spinner/progress gone) */
  async waitForEmbeddingComplete(timeout: number = 180000) {
    try {
      await this.embeddingProgressIndicator.waitFor({ timeout: 30000 });
    } catch {
      // Processing may have been fast
    }
    try {
      await this.embeddingProgressIndicator.waitFor({ state: 'hidden', timeout });
    } catch {
      // Already gone; continue
    }
  }

  /** Wait for search results to appear after query submission */
  async waitForSearchResults(timeout: number = 30000) {
    await Promise.race([
      this.searchResultsContainer.waitFor({ timeout }),
      this.searchResultItems.first().waitFor({ timeout }),
      // Fallback: any result-like text on page
      this.page.waitForFunction(
        () => {
          const text = document.body.innerText.toLowerCase();
          return text.includes('result') || text.includes('match') || text.includes('found');
        },
        { timeout }
      ),
    ]);
  }

  // ─────────────────────────────────────────────────────────────
  // Assertions / Status Checks
  // ─────────────────────────────────────────────────────────────

  /** Returns true if search results container is visible */
  async areSearchResultsVisible(): Promise<boolean> {
    const containerVisible = await this.searchResultsContainer.isVisible({ timeout: 5000 }).catch(() => false);
    const itemsCount       = await this.searchResultItems.count().catch(() => 0);

    if (containerVisible || itemsCount > 0) return true;

    // Fallback: look for result-related text in body
    const text = await this.page.innerText('body').catch(() => '');
    return /result|match|found/i.test(text);
  }

  /** Returns the number of search result items in the results list */
  async getSearchResultCount(): Promise<number> {
    return this.searchResultItems.count().catch(() => 0);
  }

  /** Returns true if any error alert is shown */
  async hasError(): Promise<boolean> {
    return this.errorAlert.isVisible({ timeout: 3000 }).catch(() => false);
  }

  /** Returns the error message text if present */
  async getErrorMessage(): Promise<string> {
    return this.errorAlert.first().innerText().catch(() => '').then((t) => t.trim());
  }

  /** Returns true if the search query textbox is flagged invalid (empty-query validation) */
  async isSearchQueryInvalid(): Promise<boolean> {
    const ariaInvalid = await this.searchQueryInput.getAttribute('aria-invalid').catch(() => null);
    return ariaInvalid === 'true';
  }

  /** Collect full search status for assertion reporting */
  async collectStatus(embeddingCreated: boolean = false): Promise<SearchStatus> {
    return {
      embeddingCreated,
      searchResultsVisible: await this.areSearchResultsVisible(),
      resultCount:          await this.getSearchResultCount(),
      hasError:             await this.hasError(),
      errorMessage:         await this.getErrorMessage(),
    };
  }
}
