// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: MIT

/**
 * vision-analysis.js
 *
 * Runs a café table snapshot image through the vision model (gemma-4-E4B on
 * the local vLLM endpoint) and returns a structured classification:
 *   { status: 'clean' | 'occupied' | 'dirty' | 'unknown', description: string }
 *
 * Used by the get_table_snapshot MCP tool to replace the previous hardcoded
 * analysis with a real, image-derived result.
 */

const http = require('http');
const { URL } = require('url');

const SNAPSHOT_BASE_URL = process.env.SNAPSHOT_BASE_URL || 'http://127.0.0.1:8088';
const VISION_MODEL_URL = process.env.VISION_MODEL_URL || 'http://localhost:8001/v1/chat/completions';
const VISION_TIMEOUT_MS = parseInt(process.env.VISION_TIMEOUT_MS || '30000', 10);
// VISION_MODEL_URL is only a *hint*, and VISION_MODEL_NAME is ignored entirely:
// both come from docker-compose defaults (port 8000 / Qwen) unless .env was
// synced to the model actually being served, and that sync is easy to miss -- a
// stale hint meant every snapshot failed with a connection error or a 404 on the
// model name. So the endpoint is discovered at runtime instead: probe
// /v1/models on the hint first, then on the ports deploy.conf assigns to its
// models, and use whatever is genuinely serving. Search list:
// VISION_DISCOVERY_PORTS.
const VISION_DISCOVERY_PORTS = (process.env.VISION_DISCOVERY_PORTS || '8000,8001,8002,8003,8005,8006')
  .split(',')
  .map((p) => p.trim())
  .filter(Boolean);
const VISION_DISCOVERY_TIMEOUT_MS = parseInt(process.env.VISION_DISCOVERY_TIMEOUT_MS || '3000', 10);

// Qwen3.6-35B-A3B -- the model install.sh actually serves -- reasons before it
// answers, spending ~400 tokens thinking about a table snapshot before emitting
// the JSON. The old budget of 120 cut it off mid-thought: the reply came back
// with finish_reason 'length' and an empty content string, so every table was
// reported as 'unknown - No analysis available.' Budget for the thinking.
const VISION_MAX_TOKENS = parseInt(process.env.VISION_MAX_TOKENS || '768', 10);
// Classifying a table is a look-and-label job, not a reasoning one, but the
// served Qwen3.6 chat template opens with <think> and the model burns 400+
// tokens deliberating -- on a real camera crop it blows past any sane cap and
// returns empty content. The template honours enable_thinking=false, which
// answers in ~30 tokens and ~2s instead of ~400 tokens and ~10s, with the same
// verdict. Set VISION_ENABLE_THINKING=1 to put the scratchpad back.
const VISION_ENABLE_THINKING = process.env.VISION_ENABLE_THINKING === '1';

const VALID_STATUSES = ['clean', 'occupied', 'dirty'];

const PROMPT = [
  'You are a café table monitor analyzing an overhead camera snapshot of a single café table.',
  'Classify the table into exactly one status:',
  '- "occupied": one or more people/customers are seated at the table.',
  '- "dirty": no people, but used cups, plates, trash, or spills are left behind.',
  '- "clean": empty and tidy, ready for the next customer.',
  'Respond with ONLY compact JSON, no markdown, in this exact shape:',
  '{"status":"clean|occupied|dirty","description":"one short sentence"}',
].join(' ');

// Small in-memory cache keyed by resolved image URL. The demo images are
// static per table, so this avoids re-analyzing the same image repeatedly.
const cache = new Map();

function resolveUrl(imageUrl) {
  if (/^https?:\/\//i.test(imageUrl)) return imageUrl;
  return SNAPSHOT_BASE_URL.replace(/\/$/, '') + imageUrl;
}

function fetchUrlBuffer(fullUrl) {
  return new Promise((resolve, reject) => {
    let parsed;
    try {
      parsed = new URL(fullUrl);
    } catch (err) {
      reject(err);
      return;
    }

    if (parsed.protocol !== 'http:') {
      reject(new Error('Snapshot URLs must use http://'));
      return;
    }
    const req = http.request(
      {
        hostname: parsed.hostname,
        port: parsed.port || 80,
        path: `${parsed.pathname}${parsed.search}`,
        method: 'GET',
      },
      (res) => {
        if (res.statusCode && res.statusCode >= 400) {
          res.resume();
          reject(new Error(`image fetch failed: HTTP ${res.statusCode}`));
          return;
        }
        const chunks = [];
        res.on('data', (chunk) => chunks.push(chunk));
        res.on('end', () =>
          resolve({
            buffer: Buffer.concat(chunks),
            contentType: res.headers['content-type'] || 'image/png',
          })
        );
      }
    );
    req.setTimeout(VISION_TIMEOUT_MS, () => req.destroy(new Error('image fetch timed out')));
    req.on('error', reject);
    req.end();
  });
}

async function fetchImageAsDataUri(fullUrl) {
  const { buffer, contentType } = await fetchUrlBuffer(fullUrl);
  return `data:${contentType};base64,${buffer.toString('base64')}`;
}

function parseAnalysis(text) {
  const raw = (text || '').trim();
  const match = raw.match(/\{[\s\S]*\}/);
  if (match) {
    try {
      const obj = JSON.parse(match[0]);
      const status = String(obj.status || '').toLowerCase().trim();
      return {
        status: VALID_STATUSES.includes(status) ? status : 'unknown',
        description: (obj.description && String(obj.description).trim()) || raw,
      };
    } catch {
      // fall through to raw-text fallback
    }
  }

  const normalized = raw.toLowerCase();
  const conclusion = normalized.match(/(?:final (?:status|classification)|therefore|conclusion|result)\s*(?:is|:|-)?\s*["']?(clean|occupied|dirty)["']?/g);
  if (conclusion && conclusion.length > 0) {
    const finalStatus = conclusion[conclusion.length - 1].match(/(clean|occupied|dirty)/)?.[1];
    if (finalStatus) return { status: finalStatus, description: raw };
  }
  if (/\b(no people|nobody|empty table|unoccupied|not occupied)\b/.test(normalized)) {
    if (/\b(used cups?|used plates?|dirty dishes?|spills?|uncleared|trash (?:left|on|remains))\b/.test(normalized)) {
      return { status: 'dirty', description: raw };
    }
    return { status: 'clean', description: raw };
  }
  if (/\b(people|person|customer|customers|seated|sitting)\b/.test(normalized)) {
    return { status: 'occupied', description: raw };
  }
  if (/\b(dirty|used cups?|plates?|trash|spill|uncleared)\b/.test(normalized)) {
    return { status: 'dirty', description: raw };
  }
  if (/\b(clean|tidy|empty|ready)\b/.test(normalized)) {
    return { status: 'clean', description: raw };
  }
  return { status: 'unknown', description: raw || 'No analysis available.' };
}

// Pull the answer text out of a chat-completion message regardless of shape.
// Some models/parsers (observed with gemma4 + --tool-call-parser gemma4) return
// `content` as an array of content parts instead of a plain string, or route a
// JSON-shaped reply into `tool_calls` because no `tools` were offered on the
// request. `(content || '').trim()` on an array throws, which previously
// surfaced as an unhandled exception and the generic "Could not analyze the
// current camera frame" error instead of a real classification.
function extractMessageText(message) {
  if (!message) return '';
  const { content } = message;
  if (typeof content === 'string') return content;
  if (Array.isArray(content)) {
    return content
      .map((part) => {
        if (typeof part === 'string') return part;
        if (part && typeof part.text === 'string') return part.text;
        return '';
      })
      .join('');
  }
  if (typeof message.reasoning_content === 'string' && message.reasoning_content) {
    return message.reasoning_content;
  }
  const toolArgs = message.tool_calls?.[0]?.function?.arguments;
  if (typeof toolArgs === 'string') return toolArgs;
  return '';
}

// Resolved { chatUrl, model } for the endpoint that answered last time.
let endpoint = null;

function candidateChatUrls() {
  const urls = [];
  const add = (u) => {
    if (u && !urls.includes(u)) urls.push(u);
  };
  add(VISION_MODEL_URL);

  // Reuse the hint's host for both host-networked containers and native runs.
  let host = '127.0.0.1';
  let scheme = 'http:';
  try {
    const parsed = new URL(VISION_MODEL_URL);
    host = parsed.hostname;
    scheme = parsed.protocol;
  } catch {
    // keep defaults
  }
  for (const port of VISION_DISCOVERY_PORTS) {
    add(`${scheme}//${host}:${port}/v1/chat/completions`);
  }
  return urls;
}

// Ask an OpenAI-compatible server what it serves. Returns the model id, or null
// if nothing is listening / it is not ready yet.
async function probeChatUrl(chatUrl) {
  const modelsUrl = `${chatUrl.replace(/\/chat\/completions\/?$/, '')}/models`;
  try {
    const resp = await fetch(modelsUrl, {
      signal: AbortSignal.timeout(VISION_DISCOVERY_TIMEOUT_MS),
    });
    if (!resp.ok) return null;
    const data = await resp.json();
    const id = data?.data?.[0]?.id;
    return typeof id === 'string' && id ? id : null;
  } catch {
    return null;
  }
}

async function resolveEndpoint(force = false) {
  if (endpoint && !force) return endpoint;

  const candidates = candidateChatUrls();
  for (const chatUrl of candidates) {
    const model = await probeChatUrl(chatUrl);
    if (model) {
      // Trust the served id over VISION_MODEL_NAME: a stale name is a hard 404.
      if (!endpoint || endpoint.chatUrl !== chatUrl || endpoint.model !== model) {
        console.log(`[Vision] using model '${model}' at ${chatUrl}`);
      }
      endpoint = { chatUrl, model };
      return endpoint;
    }
  }

  endpoint = null;
  const err = new Error(
    `no vision-capable model endpoint responded (tried: ${candidates.join(', ')})`
  );
  err.status = 503;
  throw err;
}

/**
 * Analyze a table snapshot image and return { status, description }.
 * Throws on network/model failure so the caller can fall back gracefully.
 */
async function analyzeImageDataUri(dataUri) {
  // One retry after forcing re-discovery: the served model can change between
  // requests (deploy.sh swaps which one is up), making a cached endpoint stale.
  let lastErr;
  for (const force of [false, true]) {
    try {
      const { chatUrl, model } = await resolveEndpoint(force);
      return await requestAnalysis(chatUrl, model, dataUri);
    } catch (err) {
      lastErr = err;
      endpoint = null;
    }
  }
  throw lastErr;
}

async function requestAnalysis(chatUrl, model, dataUri) {
  const body = {
    model,
    messages: [
      {
        role: 'user',
        content: [
          { type: 'text', text: PROMPT },
          { type: 'image_url', image_url: { url: dataUri } },
        ],
      },
    ],
    max_tokens: VISION_MAX_TOKENS,
    temperature: 0,
  };
  if (!VISION_ENABLE_THINKING) {
    // Ignored by servers/templates that don't define the flag, so it is safe to
    // send unconditionally to vLLM, OVMS and friends.
    body.chat_template_kwargs = { enable_thinking: false };
  }

  let resp;
  try {
    resp = await fetch(chatUrl, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      // Image transfer is required for analysis; only configure trusted model endpoints.
      // codeql[js/file-access-to-http]
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(VISION_TIMEOUT_MS),
    });
  } catch (err) {
    const wrapped = new Error(`vision model unreachable at ${chatUrl}: ${err.message}`);
    wrapped.status = 503;
    throw wrapped;
  }

  const rawBody = await resp.text();

  if (!resp.ok) {
    const err = new Error(`vision model failed: HTTP ${resp.status} ${rawBody.slice(0, 200)}`);
    err.status = 502;
    throw err;
  }

  let data;
  try {
    data = JSON.parse(rawBody);
  } catch {
    console.error('[Vision] non-JSON response from model:', rawBody.slice(0, 500));
    const err = new Error('vision model returned an unparseable response');
    err.status = 502;
    throw err;
  }

  const choice = data.choices?.[0];
  if (choice?.finish_reason === 'length') {
    console.warn(
      `[Vision] model hit the ${VISION_MAX_TOKENS}-token cap before answering; raise VISION_MAX_TOKENS`
    );
  }
  const text = extractMessageText(choice?.message);
  if (!text) {
    console.warn(
      `[Vision] empty/unrecognized content (finish_reason=${choice?.finish_reason}); raw response: ${rawBody.slice(0, 500)}`
    );
  }
  return parseAnalysis(text);
}

async function analyzeTableImage(imageUrl) {
  const fullUrl = resolveUrl(imageUrl);
  if (cache.has(fullUrl)) return cache.get(fullUrl);

  const dataUri = await fetchImageAsDataUri(fullUrl);
  const result = await analyzeImageDataUri(dataUri);
  cache.set(fullUrl, result);
  return result;
}

module.exports = { analyzeTableImage, analyzeImageDataUri };
