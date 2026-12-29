// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

// Embedded static + proxy micro-server, after Smart Classroom's server.cjs.
//
// The vite build of ../ui is served from a loopback origin and /api/* is
// proxied to the backend (with the prefix stripped). The UI is built with
// VITE_BACKEND_URL=/api (scripts/build-ui.cjs), so it never needs to know the
// backend's port, which is chosen at run time.

const path = require('path');
const express = require('express');
const { createProxyMiddleware } = require('http-proxy-middleware');

/**
 * @param {string} distPath   Absolute path to the built UI.
 * @param {string} backendUrl e.g. http://127.0.0.1:54321
 * @returns {Promise<{port: number, origin: string, close: () => void}>}
 */
function startServer(distPath, backendUrl) {
  const app = express();

  // Registered before anything that could read the body, so multipart uploads
  // (/documents) and SSE streams (/chat) pass through untouched.
  app.use(
    createProxyMiddleware({
      pathFilter: '/api',
      target: backendUrl,
      changeOrigin: true,
      pathRewrite: { '^/api': '' },
      proxyTimeout: 0,
      timeout: 0,
    }),
  );

  app.use(express.static(distPath));

  // SPA fallback for deep links / refresh.
  app.use((req, res, next) => {
    if (req.method !== 'GET') return next();
    res.sendFile(path.join(distPath, 'index.html'));
  });

  return new Promise((resolve, reject) => {
    const server = app.listen(0, '127.0.0.1', () => {
      const { port } = server.address();
      resolve({ port, origin: `http://127.0.0.1:${port}`, close: () => server.close() });
    });
    server.on('error', reject);
  });
}

module.exports = { startServer };
