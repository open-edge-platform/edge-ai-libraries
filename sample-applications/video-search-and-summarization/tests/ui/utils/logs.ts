// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import * as fs from 'fs';
import * as path from 'path';
import { config } from './config';

export class Logger {
  private logFile: string;

  constructor(testName: string = 'general') {
    const logDir = path.join(config.artifactsPath, 'logs');
    if (!fs.existsSync(logDir)) {
      fs.mkdirSync(logDir, { recursive: true });
    }
    this.logFile = path.join(logDir, `${testName}-${Date.now()}.log`);
  }

  private formatMessage(level: string, message: string): string {
    const timestamp = new Date().toISOString();
    return `[${timestamp}] [${level}] ${message}`;
  }

  private write(level: string, message: string) {
    const formatted = this.formatMessage(level, message);
    console.log(formatted);
    
    try {
      fs.appendFileSync(this.logFile, formatted + '\n');
    } catch (e) {
      console.error('Failed to write to log file:', e);
    }
  }

  info(message: string) {
    this.write('INFO', message);
  }

  warn(message: string) {
    this.write('WARN', message);
  }

  error(message: string) {
    this.write('ERROR', message);
  }

  debug(message: string) {
    if (config.verboseLogs) {
      this.write('DEBUG', message);
    }
  }

  getLogFile(): string {
    return this.logFile;
  }
}
