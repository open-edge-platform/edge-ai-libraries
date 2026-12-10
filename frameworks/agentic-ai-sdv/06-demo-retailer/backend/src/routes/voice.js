// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: MIT

const express = require('express');
const router = express.Router();

const VOICE_GATEWAY_URL = process.env.VOICE_GATEWAY_URL || 'http://localhost:8095';
const VOICE_GATEWAY_TIMEOUT_MS = Number(process.env.VOICE_GATEWAY_TIMEOUT_MS || 300000);
const MAX_AUDIO_BYTES = 25 * 1024 * 1024;

async function fetchVoiceGateway(path, options = {}) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), VOICE_GATEWAY_TIMEOUT_MS);
  try {
    return await fetch(`${VOICE_GATEWAY_URL}${path}`, {
      ...options,
      signal: controller.signal,
    });
  } finally {
    clearTimeout(timeout);
  }
}

router.get('/status', async (req, res) => {
  try {
    const response = await fetchVoiceGateway('/api/health');
    if (!response.ok) {
      return res.status(503).json({ reachable: false });
    }
    return res.json({ reachable: true, url: VOICE_GATEWAY_URL });
  } catch {
    return res.status(503).json({ reachable: false, url: VOICE_GATEWAY_URL });
  }
});

router.post(
  '/transcribe',
  express.raw({ type: ['audio/*', 'application/octet-stream'], limit: MAX_AUDIO_BYTES }),
  async (req, res) => {
    if (!Buffer.isBuffer(req.body) || req.body.length === 0) {
      return res.status(400).json({ error: 'Audio recording is required' });
    }

    const contentType = req.headers['content-type'] || 'application/octet-stream';
    const voiceLanguage = req.headers['x-voice-language'];
    const extension = contentType.includes('ogg') ? 'ogg' : 'webm';
    const form = new FormData();
    form.append('audio', new Blob([req.body], { type: contentType }), `recording.${extension}`);

    const gatewayHeaders = {};
    if (voiceLanguage && String(voiceLanguage).trim()) {
      gatewayHeaders['X-Voice-Language'] = String(voiceLanguage).trim();
    }

    try {
      const response = await fetchVoiceGateway('/api/recordings', {
        method: 'POST',
        body: form,
        headers: gatewayHeaders,
      });
      const body = await response.text();
      let result;
      try {
        result = JSON.parse(body);
      } catch {
        return res.status(502).json({ error: 'Voice gateway returned an invalid response' });
      }

      if (!response.ok) {
        return res.status(502).json({ error: result.detail || 'Voice gateway request failed' });
      }
      if (result.stt_error) {
        return res.status(502).json({ error: result.stt_error });
      }
      if (!result.transcript) {
        return res.status(422).json({ error: 'No speech was detected' });
      }

      return res.json({
        transcript: result.transcript,
        language: result.language,
        recordingId: result.id,
      });
    } catch (err) {
      const message = err.name === 'AbortError'
        ? 'Voice transcription timed out'
        : `Voice gateway unavailable: ${err.message}`;
      return res.status(502).json({ error: message });
    }
  }
);

module.exports = router;
