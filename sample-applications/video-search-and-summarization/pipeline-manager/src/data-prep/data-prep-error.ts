// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import {
  BadGatewayException,
  Logger,
  NotFoundException,
  RequestTimeoutException,
} from '@nestjs/common';
import { AxiosError } from 'axios';

/**
 * Translate a data-prep Axios failure into an HTTP error so the UI can tell a
 * timeout (408) from a missing resource (404) or a backend failure (502).
 * Anything that is not an Axios error is returned unchanged.
 */
export function mapDataPrepError(error: unknown, action: string): Error {
  if (error instanceof AxiosError) {
    const isTimeout =
      error.code === 'ECONNABORTED' || /timeout/i.test(error.message);
    const data = error.response?.data as
      { message?: string; detail?: string } | undefined;
    const upstreamMessage = data?.message || data?.detail || error.message;

    if (error.response?.status === 404) {
      return new NotFoundException(upstreamMessage);
    }

    Logger.error(`Data-prep request failed (${action}): ${upstreamMessage}`);

    if (isTimeout) {
      return new RequestTimeoutException(`Timed out while trying to ${action}`);
    }

    return new BadGatewayException(
      `Data-prep failed to ${action}: ${upstreamMessage}`,
    );
  }
  return error instanceof Error ? error : new Error(String(error));
}
