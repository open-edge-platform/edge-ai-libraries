// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import * as dotenv from 'dotenv';
import * as path from 'path';

dotenv.config();

function resolveBaseURL(): string {
  if (process.env.BASE_URL) return process.env.BASE_URL;
  const host = process.env.HOST_IP;
  const port = process.env.APP_PORT || '12345';
  if (host) return `http://${host}:${port}`;
  return `http://localhost:${port}`;
}

export const config = {
  // Application Configuration
  baseURL: resolveBaseURL(),
  appEnv: process.env.APP_ENV || 'staging',

  // Browser Configuration
  headless: process.env.HEADLESS !== 'false',
  browser: process.env.BROWSER || 'chromium',
  slowMo: parseInt(process.env.SLOW_MO || '0'),

  // Authentication (not required for VSS application)
  // These are kept for frameworks that do require login
  testUsername: process.env.TEST_USERNAME || '',
  testPassword: process.env.TEST_PASSWORD || '',

  // Timeouts
  defaultTimeout: 30000,
  actionTimeout: 10000,
  navigationTimeout: 30000,

  // AI Configuration
  aiEnabled: process.env.AI_ENABLED === 'true',
  openaiApiKey: process.env.OPENAI_API_KEY || '',
  generateTests: process.env.GENERATE_TESTS === 'true',

  // Logging
  logLevel: process.env.LOG_LEVEL || 'info',
  verboseLogs: process.env.VERBOSE_LOGS === 'true',

  // Paths
  artifactsPath: path.join(__dirname, '../artifacts'),
  reportsPath: path.join(__dirname, '../artifacts/html-report'),
  templatesPath: path.join(__dirname, '../templates'),
  promptsPath: path.join(__dirname, '../prompts'),

  // CI/CD
  isCI: process.env.CI === 'true',
  retries: process.env.CI === 'true' ? 2 : 0,
};

export function getConfig() {
  return config;
}

export function getEnv(key: string, defaultValue?: string): string {
  return process.env[key] || defaultValue || '';
}
