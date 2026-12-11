// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: MIT

const express = require('express');
const fs = require('fs');
const path = require('path');
const { analyzeImageDataUri } = require('../services/vision-analysis');

const router = express.Router();

const UPLOAD_DIR = path.join(__dirname, '..', '..', 'uploads', 'video-monitor');
const META_FILE = path.join(UPLOAD_DIR, 'meta.json');
const TABLE_LAYOUT_FILE = path.join(UPLOAD_DIR, 'table-layout.json');
const CURRENT_FRAME_FILE = path.join(UPLOAD_DIR, 'current-frame.png');
const MAX_VIDEO_BYTES = 500 * 1024 * 1024;
const MAX_FRAME_BYTES = 10 * 1024 * 1024;

const EXTENSION_BY_MIME = {
  'video/mp4': 'mp4',
  'video/webm': 'webm',
  'video/ogg': 'ogv',
  'video/quicktime': 'mov',
  'video/x-msvideo': 'avi',
};

fs.mkdirSync(UPLOAD_DIR, { recursive: true });

function readMeta() {
  try {
    return JSON.parse(fs.readFileSync(META_FILE, 'utf8'));
  } catch {
    return null;
  }
}

function writeMeta(meta) {
  // Upload metadata is intentionally persisted as JSON at a fixed server-owned path.
  // codeql[js/http-to-file-access]
  fs.writeFileSync(META_FILE, JSON.stringify(meta, null, 2));
}

function readTableLayout() {
  try {
    const layout = JSON.parse(fs.readFileSync(TABLE_LAYOUT_FILE, 'utf8'));
    return Array.isArray(layout.tables) ? layout : { tables: [] };
  } catch {
    return { tables: [] };
  }
}

function writeTableLayout(layout) {
  // Operator-defined table regions are intentionally persisted at a fixed path.
  // codeql[js/http-to-file-access]
  fs.writeFileSync(TABLE_LAYOUT_FILE, JSON.stringify(layout, null, 2));
}

function clearStoredVideoFiles() {
  for (const entry of fs.readdirSync(UPLOAD_DIR)) {
    if (!['meta.json', 'table-layout.json', 'current-frame.png'].includes(entry)) {
      fs.rmSync(path.join(UPLOAD_DIR, entry), { force: true });
    }
  }
}

router.get('/meta', (req, res) => {
  const meta = readMeta();
  if (!meta) {
    return res.json({ hasCustomVideo: false });
  }
  return res.json({
    hasCustomVideo: true,
    originalName: meta.originalName,
    uploadedAt: meta.uploadedAt,
    url: `/api/video-monitor/file/${meta.filename}`,
  });
});

router.get('/table-layout', (req, res) => {
  res.json(readTableLayout());
});

router.put('/table-layout', (req, res) => {
  const tables = req.body?.tables;
  if (!Array.isArray(tables) || tables.some((table) =>
    !Number.isInteger(table.number) || table.number < 1 ||
    (table.region && !['x', 'y', 'width', 'height'].every((key) => Number.isFinite(table.region[key])))
  )) {
    return res.status(400).json({ error: 'A valid table layout is required' });
  }

  const uniqueNumbers = new Set(tables.map((table) => table.number));
  if (uniqueNumbers.size !== tables.length) {
    return res.status(400).json({ error: 'Table numbers must be unique' });
  }

  const layout = { tables };
  writeTableLayout(layout);
  res.json(layout);
});

router.post(
  '/',
  express.raw({ type: 'video/*', limit: MAX_VIDEO_BYTES }),
  (req, res) => {
    if (!Buffer.isBuffer(req.body) || req.body.length === 0) {
      return res.status(400).json({ error: 'Video file is required' });
    }

    const contentType = req.headers['content-type'] || 'video/mp4';
    const extension = EXTENSION_BY_MIME[contentType] || 'mp4';
    const originalName = req.headers['x-file-name']
      ? decodeURIComponent(String(req.headers['x-file-name']))
      : `video.${extension}`;

    const filename = `current-video.${extension}`;

    try {
      clearStoredVideoFiles();
      // Video upload is intentional; the server selects the filename and limits body size.
      // codeql[js/http-to-file-access]
      fs.writeFileSync(path.join(UPLOAD_DIR, filename), req.body);
      const meta = { filename, originalName, uploadedAt: new Date().toISOString() };
      writeMeta(meta);
      return res.json({
        hasCustomVideo: true,
        originalName: meta.originalName,
        uploadedAt: meta.uploadedAt,
        url: `/api/video-monitor/file/${meta.filename}`,
      });
    } catch (err) {
      console.error('Failed to store uploaded video:', err);
      return res.status(500).json({ error: 'Failed to store uploaded video' });
    }
  }
);

router.post(
  '/tables/:id/analyze-frame',
  express.raw({ type: 'image/*', limit: MAX_FRAME_BYTES }),
  async (req, res) => {
    if (!Buffer.isBuffer(req.body) || req.body.length === 0) {
      return res.status(400).json({ error: 'Frame image is required' });
    }

    const contentType = req.headers['content-type'] || 'image/png';
    const dataUri = `data:${contentType};base64,${req.body.toString('base64')}`;

    try {
      const analysis = await analyzeImageDataUri(dataUri);
      res.json({ tableId: req.params.id, ...analysis, visionAvailable: true });
    } catch (err) {
      console.error('Failed to analyze video frame:', err.message);
      res.status(503).json({ error: 'Vision analysis is unavailable' });
    }
  }
);

router.post(
  '/current-frame',
  express.raw({ type: 'image/*', limit: MAX_FRAME_BYTES }),
  (req, res) => {
    if (!Buffer.isBuffer(req.body) || req.body.length === 0) {
      return res.status(400).json({ error: 'Frame image is required' });
    }

    try {
      // Camera-frame storage is intentional, size-limited, and uses a fixed filename.
      // codeql[js/http-to-file-access]
      fs.writeFileSync(CURRENT_FRAME_FILE, req.body);
      res.status(204).end();
    } catch (err) {
      console.error('Failed to store current video frame:', err);
      res.status(500).json({ error: 'Failed to store current video frame' });
    }
  }
);

router.get('/current-frame/status', (req, res) => {
  try {
    const stats = fs.statSync(CURRENT_FRAME_FILE);
    return res.json({
      available: true,
      capturedAt: stats.mtime.toISOString(),
      url: '/api/video-monitor/file/current-frame.png',
    });
  } catch {
    return res.json({ available: false });
  }
});

// express.static handles Range requests, which video playback/seeking relies on.
router.use('/file', express.static(UPLOAD_DIR));

module.exports = router;
