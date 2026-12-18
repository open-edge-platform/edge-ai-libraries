// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
export const APP_URL: string = import.meta.env.VITE_BACKEND_SERVICE_ENDPOINT;
export const ASSETS_ENDPOINT: string = import.meta.env.VITE_ASSETS_ENDPOINT;
export const SOCKET_APPEND: string = import.meta.env.VITE_SOCKET_APPEND;
export const FEATURE_SUMMARY: string = import.meta.env.VITE_FEATURE_SUMMARY;
export const FEATURE_SEARCH: string = import.meta.env.VITE_FEATURE_SEARCH;
export const FEATURE_MUX: string = import.meta.env.VITE_FEATURE_MUX;
export const FEATURE_CAMERA_CONFIG: string = import.meta.env.VITE_FEATURE_CAMERA_CONFIG;
export const NVR_API_BASE: string = import.meta.env.VITE_NVR_API_BASE;

export const FEATURE_LIVE_STREAMS: string = import.meta.env.VITE_FEATURE_LIVE_STREAMS;

/**
 * Runtime values are substituted into the bundle by env.sh at container start. A
 * placeholder that was never substituted (dev builds, older deployments) or an empty
 * value counts as unset.
 */
export const runtimeValue = (value: string | undefined): string | undefined => {
  const trimmed = value?.trim();
  return trimmed && !trimmed.startsWith('APP_') ? trimmed : undefined;
};

/** FEATURE_OFF when Metrics Manager isn't deployed, so the UI skips its health probe. */
export const FEATURE_METRICS: string = import.meta.env.VITE_FEATURE_METRICS;

export const APP_SUBTITLE: string = runtimeValue(import.meta.env.VITE_UI_SUBTITLE) ?? 'Open Edge Platform';

export const APP_VERSION: string = runtimeValue(import.meta.env.VITE_UI_VERSION) ?? __APP_VERSION__;

/** Docs release the help links point at, e.g. `2026.1`; `dev` tracks the latest docs. */
export const DOCS_VERSION: string = runtimeValue(import.meta.env.VITE_DOCS_VERSION) ?? 'dev';

export const DOCS_BASE_URL = `https://docs.openedgeplatform.intel.com/${encodeURIComponent(DOCS_VERSION)}/edge-ai-libraries/video-search-and-summarization`;
