// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { defineConfig, devices } from '@playwright/test';
import * as dotenv from 'dotenv';

dotenv.config();

// Base URL priority: BASE_URL > http://HOST_IP:APP_PORT > http://localhost:APP_PORT
function resolveBaseURL(): string {
  if (process.env.BASE_URL) return process.env.BASE_URL;
  const host = process.env.HOST_IP || 'localhost';
  const port = process.env.APP_PORT || process.env.APP_HOST_PORT || '12345';
  return `http://${host}:${port}`;
}

export default defineConfig({
  testDir: './tests',
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  // No retries: a failure must surface as-is.
  retries: 0,
  globalSetup: './global-setup.ts',
  workers: 1,
  // Summarization/embedding pipelines can take minutes on slower hardware.
  timeout: parseInt(process.env.TEST_TIMEOUT || '300000', 10),
  reporter: [
    ['html', { outputFolder: 'artifacts/html-report', open: 'never' }],
    ['junit', { outputFile: process.env.PLAYWRIGHT_JUNIT_OUTPUT_NAME || 'artifacts/junit.xml' }],
    ['list'],
  ],
  use: {
    baseURL: resolveBaseURL(),
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'retain-on-failure',
    actionTimeout: 10000,
    navigationTimeout: 30000,
    launchOptions: {
      headless: process.env.HEADLESS !== 'false',
      slowMo: parseInt(process.env.PWSLOWMO || '0', 10),
    },
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
});
