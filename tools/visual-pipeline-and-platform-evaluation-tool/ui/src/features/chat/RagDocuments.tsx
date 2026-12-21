// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { useRef, useState } from "react";
import {
  ExternalLink,
  FileText,
  LoaderCircle,
  Trash2,
  Upload,
} from "lucide-react";
import { API_BASE_URL } from "@/api/apiSlice";
import {
  type ChatModelResponse,
  type ChatServableState,
} from "@/api/api.generated";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { cn } from "@/lib/utils";
import type { RagSource } from "./chatStream";
import {
  NO_RERANKER,
  type RagDevice,
  type RagRetrieval,
} from "./useRagRetrieval";

const DEVICES: RagDevice[] = ["CPU", "GPU", "NPU"];

const STATE_LABEL: Record<ChatServableState, string> = {
  AVAILABLE: "Ready",
  LOADING: "Loading",
  NOT_LOADED: "Not loaded",
  FAILED: "Failed",
  UNAVAILABLE: "OVMS unavailable",
};

export function StateBadge({ state }: { state: ChatServableState }) {
  return (
    <Badge
      variant={
        state === "AVAILABLE"
          ? "success"
          : state === "FAILED" || state === "UNAVAILABLE"
            ? "destructive"
            : "secondary"
      }
    >
      {state === "LOADING" && <LoaderCircle className="animate-spin" />}
      {STATE_LABEL[state]}
    </Badge>
  );
}

function modelLabel(model: ChatModelResponse): string {
  return `${model.name}${model.precision ? ` (${model.precision})` : ""}`;
}

function documentFileUrl(documentId: string, page?: number): string {
  const url = `${API_BASE_URL}/rag/documents/${encodeURIComponent(documentId)}/file`;
  return page ? `${url}#page=${page}` : url;
}

/** Documents to ground answers in: upload, list and delete indexed PDFs. */
export function RagDocumentsPanel({
  rag,
  disabled,
}: {
  rag: RagRetrieval;
  disabled: boolean;
}) {
  const fileInput = useRef<HTMLInputElement | null>(null);
  const otherModelDocuments =
    rag.documents.length - rag.indexedDocuments.length;
  return (
    <section
      aria-label="Documents"
      className="space-y-3 bg-background p-4 shadow-md sm:p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold">Documents</h2>
          <p className="text-sm text-muted-foreground">
            {rag.indexedDocuments.length === 0
              ? "Upload PDFs to ask questions about them."
              : `${rag.indexedDocuments.length} document(s), ${rag.indexedDocuments.reduce((sum, d) => sum + d.chunks, 0)} chunks indexed`}
          </p>
        </div>
        <div className="flex items-center gap-2">
          {rag.embeddingState !== "AVAILABLE" && (
            <StateBadge state={rag.embeddingState} />
          )}
          {!rag.exampleLoaded && (
            <Button
              variant="outline"
              disabled={disabled || !rag.ready || rag.uploading !== null}
              title="Index the bundled Byte Burger menu (fictional restaurant)"
              onClick={() => void rag.loadExample()}
            >
              <FileText />
              Load example
            </Button>
          )}
          <Button
            variant="outline"
            disabled={disabled || !rag.ready || rag.uploading !== null}
            onClick={() => fileInput.current?.click()}
          >
            {rag.uploading ? (
              <LoaderCircle className="animate-spin" />
            ) : (
              <Upload />
            )}
            {rag.uploading ? `Indexing ${rag.uploading}...` : "Upload PDF"}
          </Button>
          <Input
            ref={fileInput}
            type="file"
            accept=".pdf,application/pdf"
            multiple
            aria-label="PDF documents"
            className="sr-only w-px"
            tabIndex={-1}
            onChange={(event) => {
              const files = Array.from(event.target.files ?? []);
              event.target.value = "";
              if (files.length > 0) void rag.upload(files);
            }}
          />
        </div>
      </div>
      {rag.embeddingModels.length === 0 && !rag.modelsLoading && (
        <p className="text-sm text-destructive">
          No embedding model installed. Install the default retrieval models
          first.
        </p>
      )}
      {rag.indexedDocuments.length > 0 && (
        <ul className="divide-y border">
          {rag.indexedDocuments.map((document) => (
            <li
              key={document.id}
              className="flex items-center gap-3 px-3 py-2 text-sm"
            >
              <FileText className="size-4 shrink-0 text-brand-accent" />
              <span
                className="min-w-0 flex-1 truncate"
                title={document.filename}
              >
                {document.filename}
              </span>
              <span className="shrink-0 text-xs text-muted-foreground">
                {document.pages} pages · {document.chunks} chunks
              </span>
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={`Open ${document.filename} in a new window`}
                title="Open in a new window"
                asChild
              >
                <a
                  href={documentFileUrl(document.id)}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  <ExternalLink className="size-4" />
                </a>
              </Button>
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={`Delete ${document.filename}`}
                disabled={disabled}
                onClick={() => void rag.remove(document.id)}
              >
                <Trash2 className="size-4" />
              </Button>
            </li>
          ))}
        </ul>
      )}
      {otherModelDocuments > 0 && (
        <p className="text-xs text-muted-foreground">
          {otherModelDocuments} document(s) indexed with another embedding model
          are not searched.
        </p>
      )}
      <p className="text-xs text-muted-foreground">
        Text is extracted from each page; scanned PDFs without a text layer
        cannot be indexed. Maximum size: 50 MiB.
      </p>
    </section>
  );
}

/** Retrieval settings shown inside the Model Configuration panel. */
export function RagRetrievalOptions({
  rag,
  disabled,
}: {
  rag: RagRetrieval;
  disabled: boolean;
}) {
  return (
    <div className="space-y-4 border-t pt-4">
      <h3 className="text-sm font-semibold">Retrieval</h3>
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <Label htmlFor="rag-embedding">Embedding model</Label>
          <StateBadge state={rag.embeddingState} />
        </div>
        <Select
          value={rag.embeddingId ?? undefined}
          disabled={disabled || rag.embeddingModels.length === 0}
          onValueChange={rag.setEmbeddingId}
        >
          <SelectTrigger
            id="rag-embedding"
            className="h-10 w-full bg-background"
          >
            <SelectValue placeholder="No embedding models found" />
          </SelectTrigger>
          <SelectContent>
            {rag.embeddingModels.map((model) => (
              <SelectItem key={model.id} value={model.id}>
                {modelLabel(model)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <Label htmlFor="rag-reranker">Reranker model</Label>
          {rag.rerankerState && <StateBadge state={rag.rerankerState} />}
        </div>
        <Select
          value={rag.rerankerId}
          disabled={disabled}
          onValueChange={rag.setRerankerId}
        >
          <SelectTrigger
            id="rag-reranker"
            className="h-10 w-full bg-background"
          >
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={NO_RERANKER}>No reranking</SelectItem>
            {rag.rerankerModels.map((model) => (
              <SelectItem key={model.id} value={model.id}>
                {modelLabel(model)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="space-y-2">
        <Label htmlFor="rag-device">Retrieval device</Label>
        <Select
          value={rag.device}
          disabled={disabled}
          onValueChange={(value) => rag.setDevice(value as RagDevice)}
        >
          <SelectTrigger id="rag-device" className="h-10 w-full bg-background">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {DEVICES.map((item) => (
              <SelectItem key={item} value={item}>
                {item}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {rag.error && (
          <p role="alert" className="text-destructive break-words text-sm">
            {rag.error}
          </p>
        )}
      </div>
      <div className="grid grid-cols-2 gap-4">
        <div className="space-y-2">
          <Label htmlFor="rag-top-k">Retrieved chunks</Label>
          <Input
            id="rag-top-k"
            type="number"
            min={1}
            max={50}
            value={rag.topK}
            disabled={disabled}
            onChange={(event) => {
              const value = Number.parseInt(event.target.value, 10);
              if (!Number.isNaN(value))
                rag.setTopK(Math.min(50, Math.max(1, value)));
            }}
            className="h-10 bg-background"
          />
        </div>
        <div className="space-y-2">
          <Label htmlFor="rag-top-n">Chunks sent to the LLM</Label>
          <Input
            id="rag-top-n"
            type="number"
            min={1}
            max={20}
            value={rag.topN}
            disabled={disabled}
            onChange={(event) => {
              const value = Number.parseInt(event.target.value, 10);
              if (!Number.isNaN(value))
                rag.setTopN(Math.min(20, Math.max(1, value)));
            }}
            className="h-10 bg-background"
          />
        </div>
      </div>
    </div>
  );
}

/** Passages that grounded an answer, shown under the assistant message. */
export function RagSources({
  sources,
  answer,
}: {
  sources: RagSource[];
  answer: string;
}) {
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  if (sources.length === 0)
    return (
      <p className="mt-2 text-xs text-muted-foreground">
        No matching passages found in the documents.
      </p>
    );
  const cited = new Set(
    Array.from(answer.matchAll(/\[(\d+)\]/g), (match) => Number(match[1])),
  );
  const toggle = (index: number) =>
    setExpanded((current) => {
      const next = new Set(current);
      if (!next.delete(index)) next.add(index);
      return next;
    });
  return (
    <details className="mt-2 text-xs">
      <summary className="cursor-pointer select-none text-muted-foreground">
        Sources ({sources.length}
        {cited.size > 0 && `, ${cited.size} cited`})
      </summary>
      <ol className="mt-2 space-y-2">
        {sources.map((source) => (
          <li
            key={source.index}
            className={cn(
              "border-l-2 pl-2",
              cited.has(source.index)
                ? "border-brand-accent"
                : "border-border opacity-70",
            )}
          >
            <p className="font-medium">
              [{source.index}] {source.filename}, page {source.page}
              {cited.has(source.index) && (
                <span className="ml-2 text-brand-accent">cited</span>
              )}
              <span className="ml-2 font-normal text-muted-foreground">
                {source.rerank_score !== null
                  ? `rerank ${source.rerank_score.toFixed(3)}`
                  : `similarity ${source.score.toFixed(3)}`}
              </span>
            </p>
            <p
              className={cn(
                "mt-1 whitespace-pre-wrap text-muted-foreground",
                !expanded.has(source.index) && "line-clamp-4",
              )}
            >
              {source.text}
            </p>
            <div className="mt-1 flex gap-4">
              <button
                type="button"
                className="text-brand-accent underline-offset-4 hover:underline"
                onClick={() => toggle(source.index)}
              >
                {expanded.has(source.index) ? "Show less" : "Show full passage"}
              </button>
              <a
                href={documentFileUrl(source.document_id, source.page)}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 text-brand-accent underline-offset-4 hover:underline"
              >
                Open page {source.page}
                <ExternalLink className="size-3" />
              </a>
            </div>
          </li>
        ))}
      </ol>
    </details>
  );
}
