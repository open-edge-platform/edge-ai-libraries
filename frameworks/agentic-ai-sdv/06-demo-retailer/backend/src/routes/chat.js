// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: MIT

const express = require('express');
const fs = require('fs');
const path = require('path');
const sharp = require('sharp');
const router = express.Router();
const { getTableStatusService } = require('../services/table-status');
const { analyzeTableImage, analyzeImageDataUri } = require('../services/vision-analysis');

const HERMES_GATEWAY_URL = process.env.HERMES_GATEWAY_URL || 'http://localhost:3001';
const HERMES_API_KEY = process.env.HERMES_API_KEY;
if (!HERMES_API_KEY) {
  throw new Error('HERMES_API_KEY is required; set it to the operator-provided Hermes API_SERVER_KEY');
}
const TABLE_LAYOUT_FILE = path.join(__dirname, '..', '..', 'uploads', 'video-monitor', 'table-layout.json');
const CURRENT_FRAME_FILE = path.join(__dirname, '..', '..', 'uploads', 'video-monitor', 'current-frame.png');
const VIDEO_MONITOR_DIR = path.dirname(CURRENT_FRAME_FILE);

function getTaughtTables() {
  try {
    const layout = JSON.parse(fs.readFileSync(TABLE_LAYOUT_FILE, 'utf8'));
    return Array.isArray(layout.tables)
      ? layout.tables.filter((table) => table.region && Number.isInteger(table.number))
      : [];
  } catch {
    return [];
  }
}

async function cropCurrentTableFrame(tableId) {
  const tableNumber = Number(String(tableId).replace('table-', ''));
  const table = getTaughtTables().find((item) => item.number === tableNumber);

  if (!table?.region) {
    const error = new Error(
      `No camera region is taught for ${tableId}. Open Video Monitor and draw this table's region first.`
    );
    error.status = 404;
    throw error;
  }
  if (!fs.existsSync(CURRENT_FRAME_FILE)) {
    const error = new Error('No recent camera frame is available. Open Video Monitor and start the camera feed first.');
    error.status = 409;
    throw error;
  }

  const image = sharp(CURRENT_FRAME_FILE);
  const metadata = await image.metadata();
  if (!metadata.width || !metadata.height) throw new Error('camera frame has no dimensions');

  const left = Math.max(0, Math.min(metadata.width - 1, Math.floor(table.region.x * metadata.width)));
  const top = Math.max(0, Math.min(metadata.height - 1, Math.floor(table.region.y * metadata.height)));
  const width = Math.max(1, Math.min(metadata.width - left, Math.ceil(table.region.width * metadata.width)));
  const height = Math.max(1, Math.min(metadata.height - top, Math.ceil(table.region.height * metadata.height)));
  const crop = await image.extract({ left, top, width, height }).png().toBuffer();
  const filename = `table-${tableNumber}-current-crop.png`;
  fs.writeFileSync(path.join(VIDEO_MONITOR_DIR, filename), crop);
  return { tableId: `table-${tableNumber}`, crop, cropUrl: `/api/video-monitor/file/${filename}` };
}

const SNAPSHOT_INTENT = /\b(show|see|view|look|display|photo|image|snapshot|picture|camera)\b/i;

function isSnapshotUserMsg(m) {
  return (
    m && m.role === 'user' && typeof m.content === 'string' &&
    SNAPSHOT_INTENT.test(m.content) && /\btable\b/i.test(m.content)
  );
}

/**
 * Drop previous table-snapshot exchanges (both the user request and the
 * assistant answer with its image + analysis) from the conversation history
 * before sending it to the agent. Leaving them in context makes the small
 * model conflate/swap one table's analysis with another's, or treat old
 * requests as still pending and dump multiple tables. Snapshot requests are
 * self-contained, so removing the whole exchange is safe while keeping normal
 * chat history intact.
 */
function sanitizeHistory(history) {
  if (!Array.isArray(history)) return [];
  return history.filter((m) => {
    if (!m || typeof m.content !== 'string') return true;
    if (m.role === 'assistant' && m.content.includes('/assets/snapshots/')) return false;
    if (isSnapshotUserMsg(m)) return false;
    return true;
  });
}

const SNAPSHOT_PROMPT =
  ' When the user asks to see, show, view, or look at a table\'s photo, image, snapshot, or camera, call the get_table_snapshot tool with the table_id (format "table-N", e.g. "table-1"), then reply with that tool call\'s returned text exactly as-is, including the markdown image link. Each table\'s snapshot and analysis are independent: only report the result returned for the requested table, and never reuse, merge, or infer analysis from any other table or from earlier messages.';

/**
 * System prompt for the experience the UI is currently showing. The agent's
 * tools resolve the same experience server-side (see services/active-experience
 * and mcp-server.js), so the persona has to match or the model describes café
 * tables while reporting grocery data. The date is pinned here because the
 * model has no clock of its own and otherwise asks the user for one.
 */
function buildSystemPrompt(experience, { includeSnapshotPrompt = true } = {}) {
  const base = experience === 'cafe'
    ? 'You are an intelligent café operations assistant for EdgeMart Café. You have access to tools for querying sales data, checking table statuses, managing orders, and coordinating with the vision AI system. Be concise and helpful. When asked about tables, use the table-status tools. When asked about sales or products, use the POS tools.'
    : 'You are an intelligent store operations assistant for EdgeMart Grocery. You have access to tools for querying sales data, products, inventory, and customers. Be concise and helpful. When asked about sales or products, use the POS tools.';
  const today =
    ` Today's date is ${new Date().toISOString().slice(0, 10)}. When the user asks about "today" or "the day", call get_sales_summary with days=0 — never ask the user to supply a date for today.`;
  return base + today + (includeSnapshotPrompt ? SNAPSHOT_PROMPT : '');
}

function buildUserMessage(message, includeCurrentFrame) {
  if (!includeCurrentFrame) return { role: 'user', content: message.trim() };

  try {
    const frame = fs.readFileSync(CURRENT_FRAME_FILE).toString('base64');
    return {
      role: 'user',
      content: [
        { type: 'text', text: message.trim() },
        { type: 'image_url', image_url: { url: `data:image/png;base64,${frame}` } },
      ],
    };
  } catch {
    return { role: 'user', content: message.trim() };
  }
}

// Initialize table status service (connects to MQTT on first use)
let tableServiceInitialized = false;

function ensureTableService() {
  if (!tableServiceInitialized) {
    const service = getTableStatusService();
    service.connect();
    tableServiceInitialized = true;
  }
}

/**
 * POST /api/chat
 * Send a message to the Hermes agent gateway and stream the response back via SSE.
 * Body: { message: string, conversationId?: string, context?: object }
 */
router.post('/', async (req, res) => {
  const { message, conversationId, context, includeCurrentFrame } = req.body;

  if (!message || typeof message !== 'string' || message.trim().length === 0) {
    return res.status(400).json({ error: 'Message is required' });
  }

  if (message.length > 10000) {
    return res.status(400).json({ error: 'Message too long (max 10000 chars)' });
  }

  // Set up SSE headers for streaming
  res.setHeader('Content-Type', 'text/event-stream');
  res.setHeader('Cache-Control', 'no-cache');
  res.setHeader('Connection', 'keep-alive');
  res.setHeader('X-Accel-Buffering', 'no');

  // Keep-alive heartbeat to prevent connection timeout during long tool-call processing
  const keepAlive = setInterval(() => {
    if (!res.writableEnded) {
      res.write(': keepalive\n\n');
    }
  }, 5000);

  // Abort Hermes request if client disconnects
  const controller = new AbortController();
  res.on('close', () => {
    if (!res.writableEnded) {
      controller.abort();
    }
    clearInterval(keepAlive);
  });

  try {
    const fetchTimeout = setTimeout(() => controller.abort(), 300000); // 5 min max

    const response = await fetch(`${HERMES_GATEWAY_URL}/v1/chat/completions`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Authorization': `Bearer ${HERMES_API_KEY}`,
      },
      signal: controller.signal,
      body: JSON.stringify({
        messages: [
          { role: 'system', content: buildSystemPrompt(req.experience) },
          ...sanitizeHistory(context?.history),
          buildUserMessage(message, includeCurrentFrame)
        ],
        stream: true,
        conversation_id: conversationId || undefined,
      }),
    });

    if (!response.ok) {
      const errText = await response.text();
      res.write(`data: ${JSON.stringify({ type: 'error', content: `Hermes gateway error: ${response.status} - ${errText}` })}\n\n`);
      res.write('data: [DONE]\n\n');
      res.end();
      return;
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let hasContent = false;

    while (true) {
      let readResult;
      try {
        readResult = await reader.read();
      } catch (readErr) {
        // Stream interrupted (Hermes dropped connection mid-response)
        console.warn('[Chat] Stream read error:', readErr.message);
        if (!hasContent) {
          res.write(`data: ${JSON.stringify({ type: 'error', content: `Stream interrupted: ${readErr.message}` })}\n\n`);
        }
        break;
      }

      const { done, value } = readResult;
      if (done) break;

      const chunk = decoder.decode(value, { stream: true });
      const lines = chunk.split('\n');

      for (const line of lines) {
        if (line.startsWith('data: ')) {
          const data = line.slice(6);
          if (data === '[DONE]') {
            res.write('data: [DONE]\n\n');
          } else {
            try {
              const parsed = JSON.parse(data);
              // Forward content chunks
              if (parsed.choices?.[0]?.delta?.content) {
                hasContent = true;
                res.write(`data: ${JSON.stringify({ type: 'content', content: parsed.choices[0].delta.content })}\n\n`);
              }
              // Forward tool call information
              if (parsed.choices?.[0]?.delta?.tool_calls) {
                res.write(`data: ${JSON.stringify({ type: 'tool_call', content: parsed.choices[0].delta.tool_calls })}\n\n`);
              }
              // Forward tool results
              if (parsed.type === 'tool_result') {
                res.write(`data: ${JSON.stringify({ type: 'tool_result', tool: parsed.tool, result: parsed.result })}\n\n`);
              }
              // Forward usage stats (token counts)
              if (parsed.usage) {
                res.write(`data: ${JSON.stringify({ type: 'usage', prompt_tokens: parsed.usage.prompt_tokens, completion_tokens: parsed.usage.completion_tokens })}\n\n`);
              }
              // Hermes agent failure (e.g. model credentials) — often no delta.content
              const choice = parsed.choices?.[0];
              if (choice?.finish_reason === 'error' || parsed.hermes?.failed || parsed.error) {
                const errMsg =
                  choice?.message?.content ||
                  parsed.error?.message ||
                  parsed.hermes?.error ||
                  'Hermes agent error';
                hasContent = true;
                res.write(`data: ${JSON.stringify({ type: 'error', content: errMsg })}\n\n`);
              }
            } catch {
              // Forward raw line if not JSON
              res.write(`data: ${JSON.stringify({ type: 'content', content: data })}\n\n`);
            }
          }
        }
      }
    }

    if (!res.writableEnded) {
      res.write('data: [DONE]\n\n');
      res.end();
    }
    clearInterval(keepAlive);
    clearTimeout(fetchTimeout);
  } catch (err) {
    clearInterval(keepAlive);
    console.error('[Chat] Hermes gateway error:', err.message);
    if (!res.writableEnded) {
      res.write(`data: ${JSON.stringify({ type: 'error', content: `Connection failed: ${err.message}. Ensure the Hermes gateway is running at ${HERMES_GATEWAY_URL}` })}\n\n`);
      res.write('data: [DONE]\n\n');
      res.end();
    }
  }
});

/**
 * POST /api/chat/message (non-streaming fallback)
 * For clients that don't support SSE.
 */
router.post('/message', async (req, res) => {
  const { message, conversationId, context, includeCurrentFrame } = req.body;

  if (!message || typeof message !== 'string' || message.trim().length === 0) {
    return res.status(400).json({ error: 'Message is required' });
  }

  if (message.length > 10000) {
    return res.status(400).json({ error: 'Message too long (max 10000 chars)' });
  }

  try {
    const response = await fetch(`${HERMES_GATEWAY_URL}/v1/chat/completions`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Authorization': `Bearer ${HERMES_API_KEY}`,
      },
      body: JSON.stringify({
        messages: [
          { role: 'system', content: buildSystemPrompt(req.experience) },
          ...sanitizeHistory(context?.history),
          buildUserMessage(message, includeCurrentFrame)
        ],
        stream: false,
        conversation_id: conversationId || undefined,
      }),
    });

    if (!response.ok) {
      const errText = await response.text();
      return res.status(response.status).json({ error: `Hermes gateway error: ${errText}` });
    }

    const data = await response.json();
    res.json({
      message: data.choices?.[0]?.message?.content || '',
      toolCalls: data.choices?.[0]?.message?.tool_calls || [],
      conversationId: data.conversation_id || conversationId,
    });
  } catch (err) {
    console.error('[Chat] Non-streaming error:', err.message);
    res.status(503).json({ error: `Hermes gateway unavailable: ${err.message}` });
  }
});

/**
 * GET /api/chat/status
 * Check Hermes gateway connectivity and table service status.
 */
router.get('/status', async (req, res) => {
  ensureTableService();
  const tableService = getTableStatusService();

  let hermesReachable = false;
  try {
    const resp = await fetch(`${HERMES_GATEWAY_URL}/health`, {
      headers: { 'Authorization': `Bearer ${HERMES_API_KEY}` },
      signal: AbortSignal.timeout(3000),
    });
    hermesReachable = resp.ok;
  } catch {
    hermesReachable = false;
  }

  res.json({
    hermes: {
      url: HERMES_GATEWAY_URL,
      reachable: hermesReachable,
    },
    tableService: tableService.getStatus(),
  });
});

/**
 * GET /api/chat/tables
 * Direct REST endpoint for table status (useful for frontend dashboard).
 */
router.get('/tables', (req, res) => {
  ensureTableService();
  const tableService = getTableStatusService();
  const allTables = tableService.getAllTables();
  const regions = new Map(
    getTaughtTables().map((table) => [`table-${table.number}`, table.region])
  );

  // Prefer the taught layout once regions have been drawn in Video Monitor, so
  // the grid mirrors the cameras the operator actually configured. On a fresh
  // install no layout exists yet (uploads/ is an empty volume), so fall back to
  // the live table set from the table-status service instead of returning
  // nothing — otherwise the sidebar grid renders empty.
  const tableIds = regions.size > 0 ? [...regions.keys()] : Object.keys(allTables);

  const result = {};
  for (const tableId of tableIds) {
    result[tableId] = {
      ...(allTables[tableId] || { id: tableId, status: 'clean' }),
      region: regions.get(tableId) || null,
    };
  }
  res.json(result);
});

/**
 * GET /api/chat/tables/:id/snapshot
 * Return the same vision-derived table analysis used by the MCP snapshot tool.
 */
router.get('/tables/:id/snapshot', async (req, res) => {
  ensureTableService();
  const tableService = getTableStatusService();
  const snapshot = tableService.getTableSnapshot(req.params.id);

  if (!snapshot.snapshotUrl) {
    return res.status(404).json({ error: `No snapshot configured for ${snapshot.tableId}` });
  }

  try {
    const analysis = await analyzeTableImage(snapshot.snapshotUrl);
    res.json({ ...snapshot, ...analysis, visionAvailable: true });
  } catch (err) {
    console.error('[Chat] table snapshot vision analysis failed:', err.message);
    res.json({
      ...snapshot,
      status: snapshot.status,
      description: 'Vision analysis is unavailable; showing the live table status.',
      visionAvailable: false,
    });
  }
});

/**
 * GET /api/chat/tables/:id/current-frame
 * Crop the taught table region from the latest Video Monitor frame and analyze
 * only that crop with the configured vision model.
 */
router.get('/tables/:id/current-frame', async (req, res) => {
  try {
    const crop = await cropCurrentTableFrame(req.params.id);
    const analysis = await analyzeImageDataUri(`data:image/png;base64,${crop.crop.toString('base64')}`);
    res.json({ ...crop, ...analysis, capturedAt: new Date().toISOString() });
  } catch (err) {
    console.error('[Chat] current table frame analysis failed:', JSON.stringify(err.message));
    res.status(err.status || 503).json({ error: err.status ? err.message : 'Could not crop and analyze the current camera frame' });
  }
});

router.get('/tables/:id/current-frame/crop', async (req, res) => {
  try {
    const crop = await cropCurrentTableFrame(req.params.id);
    res.json({ tableId: crop.tableId, cropUrl: crop.cropUrl });
  } catch (err) {
    res.status(err.status || 503).json({ error: err.status ? err.message : 'Could not crop the current camera frame' });
  }
});

router.post('/tables/:id/current-frame/analyze', async (req, res) => {
  try {
    const tableNumber = Number(String(req.params.id).replace('table-', ''));
    const filename = `table-${tableNumber}-current-crop.png`;
    const cropPath = path.join(VIDEO_MONITOR_DIR, filename);
    if (!fs.existsSync(cropPath)) {
      return res.status(409).json({ error: 'Prepare the current table crop before analyzing it.' });
    }
    const crop = fs.readFileSync(cropPath);
    const analysis = await analyzeImageDataUri(`data:image/png;base64,${crop.toString('base64')}`);
    res.json({
      tableId: `table-${tableNumber}`,
      ...analysis,
      cropUrl: `/api/video-monitor/file/${filename}`,
      capturedAt: new Date().toISOString(),
    });
  } catch (err) {
    console.error('[Chat] current table frame analysis failed:', err.message);
    res.status(err.status || 503).json({ error: err.status ? err.message : 'Could not analyze the current camera frame' });
  }
});

/**
 * GET /api/chat/tables/dirty
 * Quick endpoint for dirty tables.
 */
router.get('/tables/dirty', (req, res) => {
  ensureTableService();
  const tableService = getTableStatusService();
  res.json(tableService.getDirtyTables());
});

/**
 * POST /api/chat/tables/:id/clear
 * Mark a table as cleared via REST (alternative to agent tool call).
 */
router.post('/tables/:id/clear', (req, res) => {
  ensureTableService();
  const tableService = getTableStatusService();
  const tableId = req.params.id;
  tableService.updateTable(tableId, 'cleared', 'rest-api');
  res.json({ success: true, tableId, status: 'clean' });
});

/**
 * POST /api/chat/tables/event
 * Receive simulated vision events from the café simulator.
 * This endpoint acts as a stand-in for the external vision AI system.
 * Body: { tableId: string, event: 'occupied'|'dirty'|'cleared', source?: string, metadata?: object }
 */
router.post('/tables/event', (req, res) => {
  ensureTableService();
  const tableService = getTableStatusService();
  const { tableId, event, source, metadata } = req.body;

  if (!tableId || !event) {
    return res.status(400).json({ error: 'tableId and event are required' });
  }

  const validEvents = ['occupied', 'dirty', 'cleared', 'clean'];
  if (!validEvents.includes(event)) {
    return res.status(400).json({ error: `Invalid event. Must be one of: ${validEvents.join(', ')}` });
  }

  tableService.updateTable(tableId, event, source || 'simulator-vision', metadata || {});
  res.json({ success: true, tableId, event, timestamp: new Date().toISOString() });
});

/**
 * POST /api/chat/tables/events/batch
 * Receive multiple simulated vision events at once.
 * Body: { events: [{ tableId, event, source?, metadata? }] }
 */
router.post('/tables/events/batch', (req, res) => {
  ensureTableService();
  const tableService = getTableStatusService();
  const { events } = req.body;

  if (!Array.isArray(events) || events.length === 0) {
    return res.status(400).json({ error: 'events array is required' });
  }

  const results = [];
  for (const evt of events) {
    if (evt.tableId && evt.event) {
      tableService.updateTable(evt.tableId, evt.event, evt.source || 'simulator-vision', evt.metadata || {});
      results.push({ tableId: evt.tableId, event: evt.event, success: true });
    }
  }
  res.json({ success: true, processed: results.length, results });
});

/**
 * POST /api/chat/tables/reset
 * Reset all tables to clean state (called when simulator scene reinitializes).
 */
router.post('/tables/reset', (req, res) => {
  ensureTableService();
  const tableService = getTableStatusService();
  tableService.resetAllTables();
  res.json({ success: true, timestamp: new Date().toISOString() });
});

module.exports = router;
