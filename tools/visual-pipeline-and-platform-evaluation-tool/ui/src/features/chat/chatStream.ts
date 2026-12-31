// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { API_BASE_URL } from "@/api/apiSlice";
import type {
  ChatCompletionRequest,
  RagCompletionRequest,
} from "@/api/api.generated";

export type RagSource = {
  index: number;
  document_id: string;
  filename: string;
  page: number;
  text: string;
  score: number;
  rerank_score: number | null;
};

export type RagTimings = {
  embedding_ms?: number;
  search_ms?: number;
  rerank_ms?: number;
};

type CompletionChunk = {
  choices?: Array<{ delta?: { content?: string | null } }>;
  usage?: { completion_tokens?: number } | null;
  error?: string | { message?: string };
  sources?: RagSource[];
  timings?: RagTimings;
};

export type ChatStreamCallbacks = {
  onToken: (text: string) => void;
  onUsage: (completionTokens: number) => void;
  onSources?: (sources: RagSource[], timings: RagTimings) => void;
};

async function readError(response: Response): Promise<string> {
  try {
    const payload: unknown = await response.json();
    if (
      payload &&
      typeof payload === "object" &&
      "detail" in payload &&
      typeof payload.detail === "string"
    )
      return payload.detail;
  } catch {
    // Non-JSON responses can originate from the reverse proxy.
  }
  return `Chat request failed (HTTP ${response.status}).`;
}

function handleEvent(data: string, callbacks: ChatStreamCallbacks): boolean {
  if (data === "[DONE]") return true;
  const chunk = JSON.parse(data) as CompletionChunk;
  if (chunk.error)
    throw new Error(
      typeof chunk.error === "string"
        ? chunk.error
        : (chunk.error.message ?? "Generation failed."),
    );
  if (chunk.sources) callbacks.onSources?.(chunk.sources, chunk.timings ?? {});
  const content = chunk.choices?.[0]?.delta?.content;
  if (content) callbacks.onToken(content);
  if (chunk.usage?.completion_tokens != null)
    callbacks.onUsage(chunk.usage.completion_tokens);
  return false;
}

/** Stream an OpenAI-compatible chat completion served by OVMS through vippet. */
export async function streamChatCompletion(
  request: ChatCompletionRequest | RagCompletionRequest,
  signal: AbortSignal,
  callbacks: ChatStreamCallbacks,
  path: "/chat/completions" | "/rag/completions" = "/chat/completions",
): Promise<void> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
    cache: "no-store",
    signal,
  });
  if (!response.ok) throw new Error(await readError(response));
  if (!response.body) throw new Error("The chat response has no body.");

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let completed = false;
  try {
    while (true) {
      const { done, value } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      const events = buffer.split(/\r?\n\r?\n/);
      buffer = done ? "" : (events.pop() ?? "");
      for (const event of events) {
        const data = event
          .split(/\r?\n/)
          .filter((line) => line.startsWith("data:"))
          .map((line) => line.slice(5).trim())
          .join("\n");
        if (data && handleEvent(data, callbacks)) {
          completed = true;
          return;
        }
      }
      if (done) {
        if (!completed) {
          throw new Error("The chat stream ended before completion.");
        }
        return;
      }
    }
  } finally {
    void reader.cancel().catch(() => undefined);
  }
}
