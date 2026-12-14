// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: MIT

/**
 * Tracks which experience ("grocery" or "cafe") the UI is currently showing.
 *
 * The REST routes are already experience-aware per request (req.experience,
 * set from the X-Experience header), but the agent is not: the MCP server runs
 * as a separate host process registered with the Hermes gateway, so it never
 * sees the browser's request headers. Without this, the agent always queries
 * whichever database it was registered with (pos_grocery), which is why asking
 * the Café tab about "today's sales" reported grocery numbers — or nothing at
 * all when the grocery database had no transactions for today.
 *
 * The backend records the experience from every request that explicitly sets
 * it, and mcp-server.js reads it back over HTTP (GET /api/experience) to pick
 * the matching pool for each tool call.
 */

const EXPERIENCES = ['grocery', 'cafe'];
const DEFAULT_EXPERIENCE = 'grocery';

let active = DEFAULT_EXPERIENCE;
let updatedAt = new Date().toISOString();

function isValidExperience(value) {
  return typeof value === 'string' && EXPERIENCES.includes(value);
}

function setActiveExperience(experience) {
  if (!isValidExperience(experience) || experience === active) return false;
  active = experience;
  updatedAt = new Date().toISOString();
  console.log(`[Experience] active experience is now '${active}'`);
  return true;
}

function getActiveExperience() {
  return active;
}

function getActiveExperienceState() {
  return { experience: active, updatedAt };
}

module.exports = {
  EXPERIENCES,
  DEFAULT_EXPERIENCE,
  isValidExperience,
  setActiveExperience,
  getActiveExperience,
  getActiveExperienceState,
};
