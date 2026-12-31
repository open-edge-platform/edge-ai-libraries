// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import {
  AudioLines,
  Clock,
  Gauge,
  Hash,
  ListOrdered,
  Mic,
  Search,
  Timer,
} from "lucide-react";
import type { ReactNode } from "react";

export interface ChatResponseMetrics {
  ttftMs: number | null;
  tokensPerSecond: number | null;
  totalMs: number;
  outputTokens: number | null;
  retrievalMs?: number | null;
  rerankMs?: number | null;
  transcriptionMs?: number | null;
  firstAudioMs?: number | null;
}

function MetricCard({
  title,
  value,
  unit,
  icon,
  description,
}: {
  title: string;
  value: string;
  unit?: string;
  icon: ReactNode;
  description: string;
}) {
  return (
    <div
      role="group"
      aria-label={title}
      className="flex min-h-24 items-center gap-3 bg-background p-4 shadow-md"
      title={description}
    >
      <span className="shrink-0 bg-classic-blue/5 p-2 dark:bg-teal-chart">
        {icon}
      </span>
      <div className="min-w-0">
        <h3 className="mb-2 text-sm font-medium text-foreground">{title}</h3>
        <p className="text-2xl font-bold text-foreground">
          {value}
          {unit && (
            <span className="ml-1.5 text-sm font-semibold text-muted-foreground">
              {unit}
            </span>
          )}
        </p>
      </div>
    </div>
  );
}

function formatMs(value: number | null): { value: string; unit: string } {
  if (value === null) return { value: "--", unit: "" };
  if (value >= 1000) return { value: (value / 1000).toFixed(2), unit: "s" };
  return { value: value.toFixed(0), unit: "ms" };
}

export function ChatMetrics({
  metrics,
  showRetrieval = false,
  showVoice = false,
}: {
  metrics: ChatResponseMetrics | null;
  showRetrieval?: boolean;
  showVoice?: boolean;
}) {
  const ttft = formatMs(metrics?.ttftMs ?? null);
  const total = formatMs(metrics?.totalMs ?? null);
  const retrieval = formatMs(metrics?.retrievalMs ?? null);
  const rerank = formatMs(metrics?.rerankMs ?? null);
  const transcription = formatMs(metrics?.transcriptionMs ?? null);
  const firstAudio = formatMs(metrics?.firstAudioMs ?? null);
  return (
    <section
      aria-label="Chatbot metrics"
      aria-live="polite"
      className="min-w-0 space-y-4"
    >
      <div>
        <p className="text-xs font-medium text-muted-foreground">
          Last response
        </p>
        <h2 className="mt-1 text-lg font-semibold">Performance</h2>
      </div>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <MetricCard
          title="Time to first token"
          value={ttft.value}
          unit={ttft.unit}
          icon={<Clock className="h-6 w-6 text-orange-chart" />}
          description="Request start until the first generated token arrived"
        />
        <MetricCard
          title="Throughput"
          value={metrics?.tokensPerSecond?.toFixed(1) ?? "--"}
          unit={metrics?.tokensPerSecond != null ? "tokens/s" : ""}
          icon={<Gauge className="h-6 w-6 text-green-chart" />}
          description="Generated tokens per second after the first token"
        />
        <MetricCard
          title="Total time"
          value={total.value}
          unit={total.unit}
          icon={<Timer className="h-6 w-6 text-classic-blue" />}
          description="Request start until the response completed"
        />
        <MetricCard
          title="Output tokens"
          value={metrics?.outputTokens?.toString() ?? "--"}
          icon={<Hash className="h-6 w-6 text-muted-foreground" />}
          description="Completion tokens reported by OpenVINO Model Server"
        />
        {showRetrieval && (
          <>
            <MetricCard
              title="Retrieval"
              value={retrieval.value}
              unit={retrieval.unit}
              icon={<Search className="h-6 w-6 text-orange-chart" />}
              description="Query embedding plus vector search"
            />
            <MetricCard
              title="Reranking"
              value={rerank.value}
              unit={rerank.unit}
              icon={<ListOrdered className="h-6 w-6 text-green-chart" />}
              description="Cross-encoder reranking of the retrieved chunks"
            />
          </>
        )}
        {showVoice && (
          <>
            <MetricCard
              title="Transcription"
              value={transcription.value}
              unit={transcription.unit}
              icon={<Mic className="h-6 w-6 text-orange-chart" />}
              description="Speech-to-text of the recorded question"
            />
            <MetricCard
              title="Time to first audio"
              value={firstAudio.value}
              unit={firstAudio.unit}
              icon={<AudioLines className="h-6 w-6 text-green-chart" />}
              description="Request start until the first spoken sentence started playing"
            />
          </>
        )}
      </div>
    </section>
  );
}
