// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useRef, useState } from "react";
import { API_BASE_URL } from "@/api/apiSlice";
import {
  type ChatModelResponse,
  type ChatServableState,
  type ChatServableStatusResponse,
  useDeleteRagDocumentRagDocumentsDocumentIdDeleteMutation,
  useGetRagModelsStatusRagServablesGetQuery,
  useListRagDocumentsRagDocumentsGetQuery,
  useListRagModelsRagModelsGetQuery,
  useLoadRagModelsRagServablesPostMutation,
} from "@/api/api.generated";
import { handleApiError } from "@/lib/apiUtils";
import { toast } from "@/lib/toast";

export type RagDevice = "CPU" | "GPU" | "NPU";

export const NO_RERANKER = "none";
export const EXAMPLE_DOCUMENT = "byte-burger-menu.pdf";
const EXAMPLE_DOCUMENT_URL = `${import.meta.env.BASE_URL}samples/${EXAMPLE_DOCUMENT}`;
const EXAMPLE_DISMISSED_KEY = "vippet.rag.exampleDismissed";
const MAX_PDF_BYTES = 50 * 1024 * 1024;

function pickModel(
  models: ChatModelResponse[],
  preferred: string | null | undefined,
): ChatModelResponse | undefined {
  const shortName = preferred?.split("/").pop()?.toLowerCase();
  return (
    models.find((model) => model.name === preferred) ??
    (shortName
      ? models.find((model) => model.name.toLowerCase().includes(shortName))
      : undefined) ??
    models[0]
  );
}

function servableState(
  status: ChatServableStatusResponse | null | undefined,
  modelId: string,
  device: RagDevice,
): ChatServableState {
  if (!status || status.model_id !== modelId || status.device !== device)
    return "LOADING";
  return status.state;
}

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
  return `Upload failed (HTTP ${response.status}).`;
}

/** Retrieval models, their OVMS servables and the indexed documents of the RAG pipeline. */
export function useRagRetrieval({
  enabled,
  defaultEmbedding,
  defaultReranker,
}: {
  enabled: boolean;
  defaultEmbedding?: string | null;
  defaultReranker?: string | null;
}) {
  const {
    data: models,
    isLoading: modelsLoading,
    refetch: refetchModels,
  } = useListRagModelsRagModelsGetQuery(undefined, {
    skip: !enabled,
    refetchOnMountOrArgChange: true,
  });
  const embeddingModels = models?.embedding ?? [];
  const rerankerModels = models?.reranker ?? [];
  const [embeddingId, setEmbeddingId] = useState<string | null>(null);
  const [rerankerId, setRerankerId] = useState<string>(NO_RERANKER);
  const [device, setDevice] = useState<RagDevice>("CPU");
  const [topK, setTopK] = useState(8);
  const [topN, setTopN] = useState(3);
  const rerankerInitialized = useRef(false);

  useEffect(() => {
    if (!models) return;
    if (
      !embeddingId ||
      !models.embedding.some((model) => model.id === embeddingId)
    )
      setEmbeddingId(pickModel(models.embedding, defaultEmbedding)?.id ?? null);
    if (!rerankerInitialized.current && models.reranker.length > 0) {
      rerankerInitialized.current = true;
      setRerankerId(
        pickModel(models.reranker, defaultReranker)?.id ?? NO_RERANKER,
      );
    }
  }, [models, embeddingId, defaultEmbedding, defaultReranker]);

  const reranker = rerankerId === NO_RERANKER ? null : rerankerId;
  const [loadModels] = useLoadRagModelsRagServablesPostMutation();
  const [loadRequested, setLoadRequested] = useState(false);
  const [pollingInterval, setPollingInterval] = useState(2000);

  useEffect(() => {
    if (!enabled || !embeddingId) return;
    let active = true;
    setLoadRequested(false);
    loadModels({
      ragServablesRequest: {
        embedding_model_id: embeddingId,
        reranker_model_id: reranker,
        device,
      },
    })
      .unwrap()
      .then(() => active && setLoadRequested(true))
      .catch((failure: unknown) => {
        if (active) handleApiError(failure, "Failed to load retrieval models");
      });
    return () => {
      active = false;
    };
  }, [enabled, embeddingId, reranker, device, loadModels]);

  const { data: status } = useGetRagModelsStatusRagServablesGetQuery(
    {
      embeddingModelId: embeddingId ?? "",
      device,
      rerankerModelId: reranker,
    },
    { skip: !enabled || !embeddingId || !loadRequested, pollingInterval },
  );
  const embeddingState: ChatServableState = !embeddingId
    ? "NOT_LOADED"
    : loadRequested
      ? servableState(status?.embedding, embeddingId, device)
      : "LOADING";
  const rerankerState: ChatServableState | null = !reranker
    ? null
    : loadRequested
      ? servableState(status?.reranker, reranker, device)
      : "LOADING";
  const ready =
    embeddingState === "AVAILABLE" &&
    (rerankerState === null || rerankerState === "AVAILABLE");

  useEffect(() => {
    setPollingInterval(ready ? 0 : 2000);
  }, [ready]);

  const {
    data: documents = [],
    isSuccess: documentsLoaded,
    refetch: refetchDocuments,
  } = useListRagDocumentsRagDocumentsGetQuery(undefined, { skip: !enabled });
  const indexedDocuments = documents.filter(
    (document) => document.embedding_model_id === embeddingId,
  );
  const exampleLoaded = indexedDocuments.some(
    (document) => document.filename === EXAMPLE_DOCUMENT,
  );
  const [deleteDocument] =
    useDeleteRagDocumentRagDocumentsDocumentIdDeleteMutation();
  const [uploading, setUploading] = useState<string | null>(null);

  async function upload(files: File[]) {
    if (!embeddingId) return;
    for (const file of files) {
      if (file.size > MAX_PDF_BYTES) {
        toast.error(`${file.name} exceeds the 50 MiB limit`);
        continue;
      }
      setUploading(file.name);
      try {
        const body = new FormData();
        body.append("file", file);
        body.append("embedding_model_id", embeddingId);
        body.append("device", device);
        const response = await fetch(`${API_BASE_URL}/rag/documents`, {
          method: "POST",
          body,
          cache: "no-store",
        });
        if (!response.ok) throw new Error(await readError(response));
        toast.success(`${file.name} indexed`);
      } catch (failure) {
        toast.error(`Failed to index ${file.name}`, {
          description:
            failure instanceof Error ? failure.message : "Upload failed.",
        });
      }
    }
    setUploading(null);
    void refetchDocuments();
  }

  async function loadExample() {
    localStorage.removeItem(EXAMPLE_DISMISSED_KEY);
    try {
      const response = await fetch(EXAMPLE_DOCUMENT_URL);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const blob = await response.blob();
      await upload([
        new File([blob], EXAMPLE_DOCUMENT, { type: "application/pdf" }),
      ]);
    } catch (failure) {
      toast.error("Failed to load the example document", {
        description: failure instanceof Error ? failure.message : undefined,
      });
    }
  }

  // Decide once per visit, and not at all after the user deleted the example.
  const exampleChecked = useRef(false);
  useEffect(() => {
    if (
      !enabled ||
      !ready ||
      !documentsLoaded ||
      uploading !== null ||
      exampleChecked.current
    )
      return;
    exampleChecked.current = true;
    if (!exampleLoaded && !localStorage.getItem(EXAMPLE_DISMISSED_KEY))
      void loadExample();
  });

  async function remove(documentId: string) {
    try {
      await deleteDocument({ documentId }).unwrap();
      if (
        documents.find((document) => document.id === documentId)?.filename ===
        EXAMPLE_DOCUMENT
      )
        localStorage.setItem(EXAMPLE_DISMISSED_KEY, "1");
    } catch (failure) {
      handleApiError(failure, "Failed to delete document");
    }
  }

  return {
    modelsLoading,
    refetchModels,
    embeddingModels,
    rerankerModels,
    embeddingId,
    setEmbeddingId,
    rerankerId,
    setRerankerId,
    reranker,
    device,
    setDevice,
    topK,
    setTopK,
    topN,
    setTopN,
    embeddingState,
    rerankerState,
    error: status?.embedding.error ?? status?.reranker?.error ?? null,
    ready,
    documents,
    indexedDocuments,
    exampleLoaded,
    loadExample,
    uploading,
    upload,
    remove,
  };
}

export type RagRetrieval = ReturnType<typeof useRagRetrieval>;
