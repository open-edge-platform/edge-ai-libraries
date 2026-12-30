// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

const RELOAD_KEY = 'vss-stale-build-reload';
const RELOAD_GUARD_MS = 10_000;

/**
 * A tab opened before a redeploy still references the old build's hashed
 * lazy chunks, which no longer exist; the failed import would unmount the app.
 * Reload once to pick up the new build. The guard stops a reload loop when the
 * chunk is genuinely unavailable, letting the error surface instead.
 */
export const reloadOnStaleBuild = (): void => {
  window.addEventListener('vite:preloadError', (event) => {
    const last = Number(sessionStorage.getItem(RELOAD_KEY) ?? 0);
    if (Date.now() - last < RELOAD_GUARD_MS) return;
    sessionStorage.setItem(RELOAD_KEY, String(Date.now()));
    event.preventDefault();
    window.location.reload();
  });
};
