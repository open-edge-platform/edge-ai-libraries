# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import asyncio
import json
import logging
import os
import time
from collections.abc import AsyncIterator
from datetime import datetime

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from api import api_schemas as schemas
from ovms_chat import (
    ChatModel,
    ChatModelNotFoundError,
    ChatServableNotLoadedError,
    ChatServableStatus,
    OvmsUnavailableError,
    configure_retrieval_servables,
    embed_texts,
    get_servable_status,
    list_retrieval_models,
    open_chat_stream,
    rerank,
    retrieval_servable_name,
)
from rag_store import (
    RAG_MAX_PDF_BYTES,
    RagDocument,
    RagDocumentError,
    RagHit,
    RagStore,
    chunk_pages,
    extract_pdf_pages,
)

router = APIRouter()
logger = logging.getLogger("api.routes.rag")

RAG_INSTRUCTIONS = (
    "Answer the question using only the numbered context passages below. "
    "After each fact, cite the number of the passage that contains that exact "
    "fact, for example [2]; if facts come from different passages, cite each "
    "one separately. If the context does not contain the answer, say that the "
    "documents do not cover it."
)


def _model_response(model: ChatModel) -> schemas.ChatModelResponse:
    return schemas.ChatModelResponse(
        id=model.id, name=model.name, precision=model.precision, source=model.source
    )


def _status_response(status: ChatServableStatus) -> schemas.ChatServableStatusResponse:
    return schemas.ChatServableStatusResponse(
        model_id=status.model_id,
        device=status.device,
        servable=status.servable,
        state=schemas.ChatServableState(status.state),
        error=status.error,
    )


def _document_response(document: RagDocument) -> schemas.RagDocumentResponse:
    return schemas.RagDocumentResponse(
        id=document.id,
        filename=document.filename,
        pages=document.pages,
        chunks=document.chunks,
        embedding_model_id=document.embedding_model_id,
        created_at=datetime.fromisoformat(document.created_at),
    )


async def _servables_status(
    embedding_model_id: str, reranker_model_id: str | None, device: schemas.ChatDevice
) -> schemas.RagServablesStatusResponse:
    embedding = await get_servable_status(
        embedding_model_id,
        device,
        retrieval_servable_name("embedding", embedding_model_id, device),
    )
    reranker = None
    if reranker_model_id is not None:
        reranker = await get_servable_status(
            reranker_model_id,
            device,
            retrieval_servable_name("reranker", reranker_model_id, device),
        )
    return schemas.RagServablesStatusResponse(
        embedding=_status_response(embedding),
        reranker=_status_response(reranker) if reranker else None,
    )


@router.get("/models", response_model=schemas.RagModelsResponse)
async def list_rag_models() -> schemas.RagModelsResponse:
    """
    # List RAG Retrieval Models

    ## Operation
    Scan the models directory for OpenVINO encoder models with a tokenizer:
    embedding models (Hugging Face architecture `*Model`, for example
    `BertModel`) and rerankers (`*ForSequenceClassification`), including models
    downloaded by the Model Download service.

    ## Response Codes
    | Code | Description |
    |------|-------------|
    | 200 | Embedding and reranker models, possibly empty |
    """
    embedding, reranker = await asyncio.gather(
        asyncio.to_thread(list_retrieval_models, "embedding"),
        asyncio.to_thread(list_retrieval_models, "reranker"),
    )
    return schemas.RagModelsResponse(
        embedding=[_model_response(model) for model in embedding],
        reranker=[_model_response(model) for model in reranker],
    )


@router.post(
    "/servables", response_model=schemas.RagServablesStatusResponse, status_code=202
)
async def load_rag_models(
    body: schemas.RagServablesRequest,
) -> schemas.RagServablesStatusResponse:
    """
    # Load RAG Retrieval Models

    ## Operation
    Serve the embedding and optional reranker model on the device in OpenVINO
    Model Server, next to the chat LLM. Poll `GET /rag/servables` until both
    are `AVAILABLE`.

    ## Response Codes
    | Code | Description |
    |------|-------------|
    | 202 | Servables configured; current status returned |
    | 404 | Model not found |
    | 500 | OVMS configuration could not be written |
    """
    try:
        await asyncio.to_thread(
            configure_retrieval_servables,
            body.embedding_model_id,
            body.reranker_model_id,
            body.device,
        )
    except ChatModelNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except OSError as exc:
        logger.exception("Unable to write OVMS configuration")
        raise HTTPException(500, "Unable to write OVMS configuration.") from exc
    return await _servables_status(
        body.embedding_model_id, body.reranker_model_id, body.device
    )


@router.get("/servables", response_model=schemas.RagServablesStatusResponse)
async def get_rag_models_status(
    embedding_model_id: str = Query(min_length=1, max_length=1024),
    device: schemas.ChatDevice = Query(),
    reranker_model_id: str | None = Query(default=None, max_length=1024),
) -> schemas.RagServablesStatusResponse:
    """
    # Get RAG Retrieval Models Status

    ## Response Codes
    | Code | Description |
    |------|-------------|
    | 200 | Embedding and reranker servable status |
    """
    return await _servables_status(embedding_model_id, reranker_model_id, device)


@router.get("/documents", response_model=list[schemas.RagDocumentResponse])
async def list_rag_documents() -> list[schemas.RagDocumentResponse]:
    """
    # List Indexed Documents

    ## Response Codes
    | Code | Description |
    |------|-------------|
    | 200 | Indexed documents, oldest first |
    """
    documents = await asyncio.to_thread(RagStore().list_documents)
    return [_document_response(document) for document in documents]


@router.post("/documents", response_model=schemas.RagDocumentResponse, status_code=201)
async def upload_rag_document(
    file: UploadFile = File(description="PDF document"),
    embedding_model_id: str = Form(min_length=1, max_length=1024),
    device: schemas.ChatDevice = Form(),
) -> schemas.RagDocumentResponse:
    """
    # Upload and Index a PDF

    ## Operation
    1. Extract the text of every page
    2. Split it into overlapping chunks of about 800 characters
    3. Embed the chunks with the embedding servable loaded on `device`
    4. Store the chunks and vectors under the RAG data directory

    Scanned PDFs without a text layer cannot be indexed (no OCR).

    ## Response Codes
    | Code | Description |
    |------|-------------|
    | 201 | Indexed document |
    | 404 | Embedding model not found |
    | 409 | Embedding model not loaded on the device |
    | 413 | File larger than the upload limit |
    | 415 | Not a PDF file |
    | 422 | PDF unreadable, encrypted or without text |
    | 502 | OVMS is not reachable or failed |
    """
    filename = os.path.basename(file.filename or "document.pdf")[:255]
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(415, "Only PDF files are supported.")
    content = await file.read(RAG_MAX_PDF_BYTES + 1)
    if len(content) > RAG_MAX_PDF_BYTES:
        raise HTTPException(
            413, f"PDFs are limited to {RAG_MAX_PDF_BYTES // (1024 * 1024)} MiB."
        )
    if not content.startswith(b"%PDF"):
        raise HTTPException(415, "The file is not a PDF.")
    try:
        pages = await asyncio.to_thread(extract_pdf_pages, content)
        chunks = chunk_pages(pages)
        if not chunks:
            raise RagDocumentError(
                "No text found in the PDF. Scanned documents need OCR first."
            )
        vectors = await embed_texts(
            embedding_model_id, device, [text for _page, text in chunks]
        )
        document = await asyncio.to_thread(
            RagStore().add_document,
            filename,
            len(pages),
            chunks,
            vectors,
            embedding_model_id,
            content,
        )
    except RagDocumentError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ChatModelNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ChatServableNotLoadedError as exc:
        raise HTTPException(409, str(exc)) from exc
    except OvmsUnavailableError as exc:
        raise HTTPException(502, str(exc)) from exc
    logger.info(
        "Indexed RAG document %s (%d pages, %d chunks)",
        filename,
        document.pages,
        document.chunks,
    )
    return _document_response(document)


@router.get(
    "/documents/{document_id}/file",
    response_class=FileResponse,
    responses={200: {"content": {"application/pdf": {}}}},
)
async def get_rag_document_file(document_id: str) -> FileResponse:
    """
    # Download the Original PDF

    Served inline so that browsers open it in their PDF viewer.

    ## Response Codes
    | Code | Description |
    |------|-------------|
    | 200 | PDF file |
    | 404 | Document not found or uploaded before PDFs were stored |
    """
    found = await asyncio.to_thread(RagStore().document_file, document_id)
    if found is None:
        raise HTTPException(404, "Document file not found. Upload the PDF again.")
    document, path = found
    return FileResponse(
        path,
        media_type="application/pdf",
        filename=document.filename,
        content_disposition_type="inline",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.delete("/documents/{document_id}", status_code=204)
async def delete_rag_document(document_id: str) -> None:
    """
    # Delete an Indexed Document

    ## Response Codes
    | Code | Description |
    |------|-------------|
    | 204 | Document deleted |
    | 404 | Document not found |
    """
    if not await asyncio.to_thread(RagStore().delete_document, document_id):
        raise HTTPException(404, "Document not found.")


async def _retrieve(
    body: schemas.RagCompletionRequest, query: str
) -> tuple[list[tuple[RagHit, float | None]], dict[str, float]]:
    timings: dict[str, float] = {}
    started = time.perf_counter()
    [query_vector] = await embed_texts(
        body.embedding_model_id, body.retrieval_device, [query]
    )
    embedded = time.perf_counter()
    hits = await asyncio.to_thread(
        RagStore().search, query_vector, body.embedding_model_id, body.top_k
    )
    searched = time.perf_counter()
    timings["embedding_ms"] = (embedded - started) * 1000
    timings["search_ms"] = (searched - embedded) * 1000
    if not hits:
        return [], timings
    if body.reranker_model_id is None:
        return [(hit, None) for hit in hits[: body.top_n]], timings
    ranking = await rerank(
        body.reranker_model_id,
        body.retrieval_device,
        query,
        [hit.chunk.text for hit in hits],
        body.top_n,
    )
    timings["rerank_ms"] = (time.perf_counter() - searched) * 1000
    return [(hits[index], score) for index, score in ranking], timings


@router.post(
    "/completions",
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "Sources event followed by OpenAI-compatible completion chunks",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        }
    },
)
async def create_rag_completion(
    body: schemas.RagCompletionRequest,
) -> StreamingResponse:
    """
    # Create RAG Chat Completion

    ## Operation
    1. Embed the last user message with the embedding servable
    2. Retrieve the `top_k` most similar chunks of documents indexed with the
       same embedding model
    3. Rerank them and keep `top_n` (or keep the first `top_n` without a reranker)
    4. Add the chunks as numbered context to the system prompt
    5. Stream the completion of the chat LLM

    The first event is `data: {"sources": [...], "timings": {...}}` with the
    passages given to the LLM and the retrieval times in milliseconds.

    ## Response Codes
    | Code | Description |
    |------|-------------|
    | 200 | `text/event-stream` |
    | 404 | Model not found |
    | 409 | A model is not loaded, or no documents are indexed with the embedding model |
    | 422 | The conversation has no user message |
    | 502 | OVMS is not reachable or failed |
    """
    query = next(
        (m.content for m in reversed(body.messages) if m.role == "user"), ""
    ).strip()
    if not query:
        raise HTTPException(422, "The conversation has no user message.")
    try:
        if (
            await asyncio.to_thread(RagStore().count_chunks, body.embedding_model_id)
            == 0
        ):
            raise HTTPException(
                409, "No documents are indexed with this embedding model."
            )
        passages, timings = await _retrieve(body, query)
        context = "\n\n".join(
            f"[{number}] ({hit.chunk.filename}, page {hit.chunk.page})\n{hit.chunk.text}"
            for number, (hit, _score) in enumerate(passages, start=1)
        )
        system_prompt = "\n\n".join(
            part
            for part in (
                *(m.content.strip() for m in body.messages if m.role == "system"),
                RAG_INSTRUCTIONS,
                f"Context:\n{context}"
                if context
                else "Context: (no matching passages)",
            )
            if part
        )
        messages = [{"role": "system", "content": system_prompt}] + [
            m.model_dump() for m in body.messages if m.role != "system"
        ]
        client, response = await open_chat_stream(
            body.model_id,
            body.device,
            {
                "messages": messages,
                "temperature": body.temperature,
                "top_p": body.top_p,
                "max_tokens": body.max_tokens,
                "chat_template_kwargs": {"enable_thinking": body.enable_thinking},
            },
        )
    except ChatModelNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ChatServableNotLoadedError as exc:
        raise HTTPException(409, str(exc)) from exc
    except OvmsUnavailableError as exc:
        raise HTTPException(502, str(exc)) from exc

    sources = {
        "sources": [
            {
                "index": number,
                "document_id": hit.chunk.document_id,
                "filename": hit.chunk.filename,
                "page": hit.chunk.page,
                "text": hit.chunk.text,
                "score": round(hit.score, 4),
                "rerank_score": None if score is None else round(score, 4),
            }
            for number, (hit, score) in enumerate(passages, start=1)
        ],
        "timings": {key: round(value, 2) for key, value in timings.items()},
    }

    async def stream() -> AsyncIterator[bytes]:
        try:
            yield f"data: {json.dumps(sources)}\n\n".encode()
            async for chunk in response.aiter_raw():
                yield chunk
        finally:
            await response.aclose()
            await client.aclose()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
