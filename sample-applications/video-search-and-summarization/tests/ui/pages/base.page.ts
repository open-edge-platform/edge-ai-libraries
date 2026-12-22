// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { Page } from '@playwright/test';

export class BasePage {
  constructor(protected page: Page) {}

  /**
   * Navigate to a specific path
   */
  async goto(path: string = '') {
    await this.page.goto(path);
  }

  /**
   * Wait for page to be loaded
   */
  async waitForPageLoad(timeout: number = 30000) {
    await this.page.waitForLoadState('networkidle', { timeout });
  }

  /**
   * Get page title
   */
  async getPageTitle(): Promise<string> {
    return this.page.title();
  }

  /**
   * Get current URL
   */
  async getCurrentURL(): Promise<string> {
    return this.page.url();
  }

  /**
   * Take a screenshot
   */
  async takeScreenshot(name: string) {
    await this.page.screenshot({ path: `artifacts/${name}.png` });
  }

  /**
   * Wait for an element with role
   */
  async waitForElement(role: string, name: string, timeout: number = 10000) {
    await this.page.getByRole(role as any, { name }).waitFor({ timeout });
  }

  /**
   * Check if element is visible
   */
  async isElementVisible(role: string, name: string): Promise<boolean> {
    try {
      return await this.page.getByRole(role as any, { name }).isVisible({ timeout: 5000 });
    } catch {
      return false;
    }
  }

  /**
   * Get element text
   */
  async getElementText(role: string, name: string): Promise<string> {
    return this.page.getByRole(role as any, { name }).textContent() || '';
  }

  /**
   * Click element
   */
  async click(role: string, name: string) {
    await this.page.getByRole(role as any, { name }).click();
  }

  /**
   * Fill text input
   */
  async fillText(label: string, text: string) {
    await this.page.getByLabel(label).fill(text);
  }

  /**
   * Get page content for AI analysis
   */
  async getPageContent(): Promise<string> {
    return this.page.content();
  }

  /**
   * Execute script on page
   */
  async executeScript(script: string): Promise<any> {
    return this.page.evaluate((s) => eval(s), script);
  }
}
