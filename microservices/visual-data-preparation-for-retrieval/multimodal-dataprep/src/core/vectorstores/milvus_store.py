# Copyright (C) 2025 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Milvus implementation of :class:`BaseVectorStore`.

Encapsulates all ``langchain_milvus`` specifics. The behaviors below were
validated against a real Milvus 2.6.x standalone container during the
dependency/PoC spike and MUST be preserved:

1. Connection is passed as ``connection_args={"uri": "http://host:port"}`` —
   supplying host/port separately made the internal ``MilvusClient`` default to
   port 19530 regardless of configuration.
2. After the store is constructed, an ORM-style connection is registered via
   ``pymilvus.connections.connect(alias=..., uri=...)`` so langchain_milvus
   0.3.3's ``col`` property (used by ``_extract_fields`` during inserts)
   resolves; without it ``add_embeddings`` raises ``ConnectionNotExistException``.
3. ``enable_dynamic_field=True`` preserves list/nested metadata as-is, so the
   metadata adapter is near pass-through (no VDMS-style list flattening).
4. ``add_embeddings`` returns int64 primary keys; they are normalized to ``str``
   for the common contract.
5. Proxy env vars are cleared for the Milvus host so localhost/in-cluster gRPC
   is not routed through an HTTP proxy.
"""

from __future__ import annotations

import os
import re
import threading
from typing import List, Optional
from urllib.parse import urlparse

from langchain_core.embeddings import Embeddings

from src.common import Strings, logger, settings
from src.core.vectorstores.base import BaseVectorStore
from src.core.vectorstores.factory import register_backend
from src.core.vectorstores.metadata import project_to_canonical

_BATCH_SIZE = 200
# Page size for pk scans and partial upserts during metadata updates.
_UPDATE_BATCH_SIZE = 1000

# Milvus boolean-expression filters are built as strings, so identifiers
# interpolated into them (video_id, bucket_name) are restricted to a strict
# allowlist to eliminate any expression-injection surface. Storage bucket names
# and generated video ids only ever contain these characters.
_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z0-9._-]+$")


class _DummyEmbedding(Embeddings):
    """Minimal embedding shim; langchain_milvus requires one but
    ``add_embeddings`` consumes precomputed vectors directly."""

    def embed_documents(self, texts):
        raise NotImplementedError("Use add_embeddings() with precomputed vectors")

    def embed_query(self, text):
        raise NotImplementedError("Use add_embeddings() with precomputed vectors")


@register_backend("milvus")
class MilvusVectorStore(BaseVectorStore):
    """Vector store backed by Milvus via ``langchain_milvus``."""

    def __init__(
        self,
        host: Optional[str] = None,
        port: Optional[str] = None,
        uri: Optional[str] = None,
        collection_name: Optional[str] = None,
    ) -> None:
        self.collection_name = collection_name or settings.DB_COLLECTION
        self.metric_type = (settings.VDB_METRIC_TYPE or "IP").upper()
        self.index_type = (settings.VDB_INDEX_TYPE or "FLAT").upper()
        self.uri = self._resolve_uri(host, port, uri)
        self.store = None  # langchain_milvus.Milvus, lazily constructed
        self._connect_lock = threading.Lock()

    @staticmethod
    def _resolve_uri(
        host: Optional[str], port: Optional[str], uri: Optional[str]
    ) -> str:
        explicit_uri = uri or settings.MILVUS_URI
        if explicit_uri:
            return explicit_uri
        resolved_host = host or settings.MILVUS_HOST or "localhost"
        resolved_port = port or settings.MILVUS_PORT or "19530"
        return f"http://{resolved_host}:{resolved_port}"

    def _disable_proxy_for_host(self) -> None:
        """Ensure gRPC to the Milvus host bypasses any configured HTTP proxy."""
        hostname = urlparse(self.uri).hostname or "localhost"
        existing = os.environ.get("no_proxy", "") or os.environ.get("NO_PROXY", "")
        entries = {e.strip() for e in existing.split(",") if e.strip()}
        entries.update({hostname, "localhost", "127.0.0.1"})
        joined = ",".join(sorted(entries))
        os.environ["no_proxy"] = joined
        os.environ["NO_PROXY"] = joined

    def connect(self) -> None:
        if self.store is not None:
            return
        # Double-checked locking: connect() runs inside the EmbeddingClient
        # singleton init, which is not itself locked, so guard construction so
        # concurrent worker threads cannot race into building two stores or
        # registering the ORM alias twice.
        with self._connect_lock:
            if self.store is not None:
                return
            try:
                from langchain_milvus import Milvus
                from pymilvus import connections

                self._disable_proxy_for_host()

                uri = self.uri

                # langchain_milvus binds its ORM ``col`` property to
                # ``self.alias`` (the MilvusClient's internal ``cm-<id>``
                # handle), which it never registers in pymilvus' ORM connection
                # registry. When the target collection ALREADY EXISTS,
                # ``_init()`` touches ``col`` during construction and raises
                # ``ConnectionNotExistException`` before we get a chance to
                # register the connection. Register the ORM connection under
                # that alias *before* ``_init`` runs so both first-time creation
                # and existing-collection (restart / redeploy) paths work.
                class _ORMAwareMilvus(Milvus):  # noqa: N801 - local shim
                    def _init(self, *args, **kwargs):
                        if not connections.has_connection(self.alias):
                            connections.connect(alias=self.alias, uri=uri)
                        return super()._init(*args, **kwargs)

                # Quirk 1: pass the full URI via connection_args.
                store = _ORMAwareMilvus(
                    embedding_function=_DummyEmbedding(),
                    collection_name=self.collection_name,
                    connection_args={"uri": uri},
                    enable_dynamic_field=True,  # Quirk 3: preserve list/nested metadata
                    index_params={
                        "metric_type": self.metric_type,
                        "index_type": self.index_type,
                    },
                    auto_id=True,
                )

                # Safety net: ensure the ORM connection remains registered for
                # the alias used by subsequent inserts/reads.
                alias = getattr(store, "alias", None) or "default"
                if not connections.has_connection(alias):
                    connections.connect(alias=alias, uri=uri)

                # Publish only after fully constructed + connected so a partial
                # store is never observed by another thread.
                self.store = store

                logger.info(
                    "Milvus initialized - collection: %s (%s/%s) at %s",
                    self.collection_name,
                    self.metric_type,
                    self.index_type,
                    self.uri,
                )
            except Exception as ex:
                logger.error("Error initializing Milvus: %s", ex)
                raise Exception(Strings.db_conn_error)

    def clean_metadata(self, metadata: dict) -> dict:
        """Project onto the canonical contract, then drop ``None`` values.

        Lists and nested values are preserved as-is because Milvus dynamic
        fields are enabled.
        """
        return {
            key: value
            for key, value in project_to_canonical(metadata).items()
            if value is not None
        }

    def add_embeddings(
        self,
        texts: List[str],
        embeddings: List[List[float]],
        metadatas: List[dict],
        ids: Optional[List[str]] = None,
    ) -> List[str]:
        if not embeddings:
            return []
        self.connect()

        cleaned_metadatas = [self.clean_metadata(m or {}) for m in metadatas]
        generated_ids: List[str] = []

        for start_idx in range(0, len(embeddings), _BATCH_SIZE):
            end_idx = min(start_idx + _BATCH_SIZE, len(embeddings))
            batch_texts = texts[start_idx:end_idx]
            batch_embeddings = embeddings[start_idx:end_idx]
            batch_metadatas = cleaned_metadatas[start_idx:end_idx]

            inserted = self.store.add_embeddings(
                texts=batch_texts,
                embeddings=batch_embeddings,
                metadatas=batch_metadatas,
            )
            # Quirk 4: normalize int64 pks to str.
            generated_ids.extend(str(i) for i in inserted)

        logger.info("Stored %d embeddings in Milvus", len(generated_ids))
        return generated_ids

    def update_index(self) -> None:
        """No-op: Milvus indexes eagerly; nothing to flush at teardown."""
        logger.debug("Milvus update_index() is a no-op (eager indexing).")

    def delete_embeddings(self, bucket_name: str, video_id: str) -> int:
        """Delete all Milvus vectors for a video via a boolean-expression filter.

        Both identifiers are validated against a strict allowlist before being
        interpolated into the Milvus ``expr`` string, so there is no
        expression-injection surface. ``langchain_milvus``' ``delete`` returns a
        boolean rather than a count, so this returns ``-1`` on success (and ``0``
        when the delete call reports failure/no-op).
        """
        for name, value in (("bucket_name", bucket_name), ("video_id", video_id)):
            if not value or not _SAFE_IDENTIFIER.match(value):
                raise ValueError(f"Unsafe {name} for Milvus delete: {value!r}")

        self.connect()
        expr = f'video_id == "{video_id}" and bucket_name == "{bucket_name}"'
        try:
            deleted = self.store.delete(expr=expr)
        except Exception as exc:
            logger.error(
                "Milvus delete failed for %s/%s: %s", bucket_name, video_id, exc
            )
            raise
        logger.info(
            "Deleted Milvus vectors for video %s in bucket %s (ok=%s)",
            video_id,
            bucket_name,
            deleted,
        )
        return -1 if deleted else 0

    def delete_bucket_embeddings(self, bucket_name: str) -> int:
        """Delete every Milvus vector belonging to a bucket via a filter expression."""
        if not bucket_name or not _SAFE_IDENTIFIER.match(bucket_name):
            raise ValueError(f"Unsafe bucket_name for Milvus delete: {bucket_name!r}")

        self.connect()
        expr = f'bucket_name == "{bucket_name}"'
        try:
            deleted = self.store.delete(expr=expr)
        except Exception as exc:
            logger.error("Milvus bucket delete failed for %s: %s", bucket_name, exc)
            raise
        logger.info("Deleted Milvus vectors for bucket %s (ok=%s)", bucket_name, deleted)
        return -1 if deleted else 0

    def delete_embeddings_before(
        self, bucket_name: str, video_id: str, cutoff_epoch: float
    ) -> int:
        """Delete a video's Milvus vectors older than ``cutoff_epoch``.

        Identifiers are allowlist-validated and the cutoff is coerced to a float
        before interpolation, so the ``expr`` string has no injection surface.
        """
        for name, value in (("bucket_name", bucket_name), ("video_id", video_id)):
            if not value or not _SAFE_IDENTIFIER.match(value):
                raise ValueError(f"Unsafe {name} for Milvus delete: {value!r}")
        cutoff = float(cutoff_epoch)

        self.connect()
        expr = (
            f'video_id == "{video_id}" and bucket_name == "{bucket_name}" '
            f"and ingest_epoch < {cutoff}"
        )
        try:
            deleted = self.store.delete(expr=expr)
        except Exception as exc:
            logger.error(
                "Milvus retention delete failed for %s/%s: %s",
                bucket_name,
                video_id,
                exc,
            )
            raise
        logger.info(
            "Pruned Milvus vectors for %s/%s older than %.0f (ok=%s)",
            bucket_name,
            video_id,
            cutoff,
            deleted,
        )
        return -1 if deleted else 0

    def count_embeddings(self, bucket_name: str, video_id: str) -> int:
        """Count Milvus entities currently stored for one video."""
        for name, value in (("bucket_name", bucket_name), ("video_id", video_id)):
            if not value or not _SAFE_IDENTIFIER.match(value):
                raise ValueError(f"Unsafe {name} for Milvus count: {value!r}")

        self.connect()
        expr = f'video_id == "{video_id}" and bucket_name == "{bucket_name}"'
        results = self.store.col.query(
            expr=expr,
            output_fields=["count(*)"],
            consistency_level="Strong",
        )
        if not results or "count(*)" not in results[0]:
            raise RuntimeError(f"Milvus returned no count for {bucket_name}/{video_id}.")
        return int(results[0]["count(*)"])

    def update_embeddings_metadata(
        self, bucket_name: str, video_id: str, metadata: dict
    ) -> int:
        """Overwrite metadata on a video's Milvus vectors via partial upsert.

        Primary keys are paged with ``query_iterator`` and each page is sent to
        ``upsert(..., partial_update=True)`` carrying only the pk and the new
        fields, so vectors and all other (dynamic) fields are preserved.
        Because the collection uses ``auto_id``, Milvus assigns new primary keys
        to the upserted rows; nothing outside this service references them.
        Identifiers are allowlist-validated before entering the filter ``expr``.
        """
        for name, value in (("bucket_name", bucket_name), ("video_id", video_id)):
            if not value or not _SAFE_IDENTIFIER.match(value):
                raise ValueError(f"Unsafe {name} for Milvus update: {value!r}")
        fields = self.clean_metadata(metadata)
        if not fields:
            return 0

        self.connect()
        client = self.store.client
        pk_field = self.store._primary_field
        expr = f'video_id == "{video_id}" and bucket_name == "{bucket_name}"'

        pks: List = []
        iterator = client.query_iterator(
            self.collection_name,
            filter=expr,
            output_fields=[pk_field],
            batch_size=_UPDATE_BATCH_SIZE,
        )
        try:
            while True:
                page = iterator.next()
                if not page:
                    break
                pks.extend(row[pk_field] for row in page)
        finally:
            iterator.close()

        updated = 0
        for start in range(0, len(pks), _UPDATE_BATCH_SIZE):
            rows = [
                {pk_field: pk, **fields}
                for pk in pks[start : start + _UPDATE_BATCH_SIZE]
            ]
            result = client.upsert(self.collection_name, data=rows, partial_update=True)
            updated += int(result.get("upsert_count", len(rows)))

        logger.info(
            "Updated metadata on %d Milvus vectors for %s/%s",
            updated,
            bucket_name,
            video_id,
        )
        return updated

    def health(self) -> dict:
        status = {"backend": "milvus", "collection": self.collection_name}
        try:
            from pymilvus import connections

            self._disable_proxy_for_host()
            alias = "health_check"
            connections.connect(alias=alias, uri=self.uri)
            connections.disconnect(alias)
            status["status"] = "ok"
        except Exception as exc:
            status["status"] = "error"
            status["error"] = str(exc)
        return status
