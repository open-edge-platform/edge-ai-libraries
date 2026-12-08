// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import type { Node } from "@xyflow/react";

type IntegerRange = { min: number; max: number };

const INFERENCE_NODE_TYPES = new Set([
  "gvadetect",
  "gvaclassify",
  "gvainference",
]);

// Ranges reported by `gst-inspect-1.0` for the DL Streamer inference elements.
const INTEGER_PROPERTY_RANGES: Record<string, IntegerRange> = {
  "batch-size": { min: 0, max: 1024 },
  nireq: { min: 0, max: 1024 },
  "inference-interval": { min: 1, max: 4294967295 },
};

// No leading zeros: GStreamer parses "08" as an invalid octal number.
const WHOLE_NUMBER = /^(0|[1-9]\d*)$/;

export const getNodePropertyError = (
  nodeType: string | undefined,
  key: string,
  value: unknown,
): string | null => {
  if (!nodeType || !INFERENCE_NODE_TYPES.has(nodeType)) return null;

  const range = INTEGER_PROPERTY_RANGES[key];
  if (!range) return null;

  // An empty value removes the property, so the element default is used.
  const text = String(value ?? "").trim();
  if (text === "") return null;

  const isValid =
    WHOLE_NUMBER.test(text) &&
    Number(text) >= range.min &&
    Number(text) <= range.max;

  return isValid
    ? null
    : `Enter a whole number from ${range.min} to ${range.max}`;
};

export const findInvalidNodeProperties = (nodes: readonly Node[]): string[] =>
  nodes.flatMap((node) =>
    Object.entries(node.data ?? {})
      .filter(([key, value]) => getNodePropertyError(node.type, key, value))
      .map(([key]) => key),
  );
