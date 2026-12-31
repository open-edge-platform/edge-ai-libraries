# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Lightweight in-process document store for the RAG pipeline.

PDF text is split into overlapping chunks, embedded by the OVMS embedding
servable and stored per document under ``RAG_DATA_DIR`` (``meta.json``,
``chunks.json``, ``vectors.npy`` and the original ``document.pdf``). Search is an exact cosine similarity
over the normalized vectors of documents indexed with the same embedding model.
"""

import io
import json
import logging
import os
import re
import shutil
import threading
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

import numpy as np
from pypdf import PageObject, PdfReader
from pypdf.errors import PdfReadError

logger = logging.getLogger("rag_store")

RAG_DATA_DIR = os.path.normpath(os.getenv("RAG_DATA_DIR", "/rag"))
RAG_MAX_PDF_BYTES = int(os.getenv("RAG_MAX_PDF_BYTES", str(50 * 1024 * 1024)))
RAG_MAX_PAGES = 1000
RAG_MAX_CHUNKS = 10000
CHUNK_SIZE = 800
CHUNK_OVERLAP = 150

_DOCUMENT_ID_LENGTH = 32
_PDF_FILENAME = "document.pdf"
_COLUMN_GAP = re.compile(r"\s{3,}")
_TOKEN = re.compile(r"\S+\s*")


class RagDocumentError(Exception):
    """The uploaded document cannot be indexed."""


@dataclass(frozen=True)
class RagDocument:
    id: str
    filename: str
    pages: int
    chunks: int
    embedding_model_id: str
    created_at: str


@dataclass(frozen=True)
class RagChunk:
    document_id: str
    filename: str
    page: int
    text: str


@dataclass(frozen=True)
class RagHit:
    chunk: RagChunk
    score: float


def _layout_text(text: str) -> str:
    """Turn layout-mode text into compact lines, with table cells joined by `` | ``."""
    lines = (
        " | ".join(cell for cell in _COLUMN_GAP.split(line.strip()) if cell)
        for line in text.splitlines()
    )
    return "\n".join(line for line in lines if line)


def _page_text(page: PageObject) -> str:
    # Layout mode keeps a table row's cells on one line; plain mode splits them.
    try:
        return _layout_text(page.extract_text(extraction_mode="layout"))
    except Exception:  # noqa: BLE001 - layout mode fails on some odd PDFs
        return page.extract_text() or ""


def extract_pdf_pages(content: bytes) -> list[str]:
    """Return the text of each PDF page."""
    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            raise RagDocumentError("Encrypted PDFs are not supported.")
        if len(reader.pages) > RAG_MAX_PAGES:
            raise RagDocumentError(f"PDFs are limited to {RAG_MAX_PAGES} pages.")
        return [_page_text(page) for page in reader.pages]
    except (PdfReadError, ValueError, OSError) as exc:
        raise RagDocumentError("The file is not a readable PDF.") from exc


def split_text(text: str) -> list[str]:
    """Split *text* into chunks of about CHUNK_SIZE characters on word boundaries.

    Line breaks are kept and other whitespace is collapsed. Consecutive chunks
    overlap by about CHUNK_OVERLAP characters so that a sentence cut at a
    boundary is still found whole in one of them.
    """
    tokens = [
        word.rstrip() + ("\n" if "\n" in word else " ") for word in _TOKEN.findall(text)
    ]
    chunks: list[str] = []
    start = 0
    while start < len(tokens):
        end, length = start, 0
        while end < len(tokens) and (
            end == start or length + len(tokens[end]) <= CHUNK_SIZE
        ):
            length += len(tokens[end])
            end += 1
        chunks.append("".join(tokens[start:end]).strip())
        if end >= len(tokens):
            break
        overlap_start, overlap = end, 0
        while overlap_start > start + 1 and overlap < CHUNK_OVERLAP:
            overlap_start -= 1
            overlap += len(tokens[overlap_start])
        start = overlap_start
    return chunks


def chunk_pages(pages: list[str]) -> list[tuple[int, str]]:
    """Return ``(1-based page number, chunk text)`` pairs."""
    chunks = [
        (number, chunk)
        for number, text in enumerate(pages, start=1)
        for chunk in split_text(text)
    ]
    if len(chunks) > RAG_MAX_CHUNKS:
        raise RagDocumentError(f"Documents are limited to {RAG_MAX_CHUNKS} chunks.")
    return chunks


def _normalize(vectors: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return vectors / np.maximum(norms, 1e-12)


class RagStore:
    """Thread-safe singleton holding the indexed documents in memory."""

    _instance: "RagStore | None" = None
    _instance_lock = threading.Lock()

    def __new__(cls) -> "RagStore":
        with cls._instance_lock:
            if cls._instance is None:
                instance = super().__new__(cls)
                instance._lock = threading.Lock()
                instance._documents = {}
                instance._loaded = False
                cls._instance = instance
            return cls._instance

    _lock: threading.Lock
    _documents: dict[str, tuple[RagDocument, list[RagChunk], np.ndarray]]
    _loaded: bool

    @property
    def _root(self) -> str:
        return os.path.join(RAG_DATA_DIR, "documents")

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if not os.path.isdir(self._root):
            return
        for document_id in sorted(os.listdir(self._root)):
            folder = os.path.join(self._root, document_id)
            try:
                with open(os.path.join(folder, "meta.json"), encoding="utf-8") as f:
                    document = RagDocument(**json.load(f))
                with open(os.path.join(folder, "chunks.json"), encoding="utf-8") as f:
                    chunks = [RagChunk(**item) for item in json.load(f)]
                vectors = np.load(os.path.join(folder, "vectors.npy"))
            except (OSError, ValueError, TypeError) as exc:
                logger.warning("Skipping unreadable RAG document %s: %s", folder, exc)
                continue
            if len(chunks) != len(vectors):
                logger.warning("Skipping inconsistent RAG document %s", folder)
                continue
            self._documents[document.id] = (document, chunks, vectors)

    def list_documents(self) -> list[RagDocument]:
        with self._lock:
            self._load()
            return sorted(
                (entry[0] for entry in self._documents.values()),
                key=lambda document: document.created_at,
            )

    def add_document(
        self,
        filename: str,
        pages: int,
        chunks: list[tuple[int, str]],
        vectors: list[list[float]],
        embedding_model_id: str,
        pdf: bytes,
    ) -> RagDocument:
        if not chunks or len(chunks) != len(vectors):
            raise RagDocumentError("The document has no indexable text.")
        document = RagDocument(
            id=uuid.uuid4().hex,
            filename=filename,
            pages=pages,
            chunks=len(chunks),
            embedding_model_id=embedding_model_id,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        records = [RagChunk(document.id, filename, page, text) for page, text in chunks]
        matrix = _normalize(np.asarray(vectors, dtype=np.float32))
        folder = os.path.join(self._root, document.id)
        with self._lock:
            self._load()
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "meta.json"), "w", encoding="utf-8") as f:
                json.dump(asdict(document), f)
            with open(os.path.join(folder, "chunks.json"), "w", encoding="utf-8") as f:
                json.dump([asdict(record) for record in records], f)
            np.save(os.path.join(folder, "vectors.npy"), matrix)
            with open(os.path.join(folder, _PDF_FILENAME), "wb") as f:
                f.write(pdf)
            self._documents[document.id] = (document, records, matrix)
        return document

    def document_file(self, document_id: str) -> tuple[RagDocument, str] | None:
        """Return the document and the path of its original PDF, if stored."""
        with self._lock:
            self._load()
            entry = self._documents.get(document_id)
        if entry is None:
            return None
        path = os.path.join(self._root, entry[0].id, _PDF_FILENAME)
        return (entry[0], path) if os.path.isfile(path) else None

    def delete_document(self, document_id: str) -> bool:
        if len(document_id) != _DOCUMENT_ID_LENGTH or not document_id.isalnum():
            return False
        with self._lock:
            self._load()
            if self._documents.pop(document_id, None) is None:
                return False
            shutil.rmtree(os.path.join(self._root, document_id), ignore_errors=True)
            return True

    def search(
        self, query_vector: list[float], embedding_model_id: str, top_k: int
    ) -> list[RagHit]:
        """Return the *top_k* chunks most similar to *query_vector*."""
        with self._lock:
            self._load()
            entries = [
                (chunks, vectors)
                for document, chunks, vectors in self._documents.values()
                if document.embedding_model_id == embedding_model_id
            ]
        if not entries:
            return []
        chunks = [chunk for entry_chunks, _ in entries for chunk in entry_chunks]
        matrix = np.concatenate([vectors for _, vectors in entries])
        query = _normalize(np.asarray([query_vector], dtype=np.float32))[0]
        if matrix.shape[1] != query.shape[0]:
            return []
        scores = matrix @ query
        order = np.argsort(-scores)[:top_k]
        return [RagHit(chunks[i], float(scores[i])) for i in order]

    def count_chunks(self, embedding_model_id: str) -> int:
        with self._lock:
            self._load()
            return sum(
                document.chunks
                for document, _, _ in self._documents.values()
                if document.embedding_model_id == embedding_model_id
            )
