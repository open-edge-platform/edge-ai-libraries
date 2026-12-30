# Copyright (C) 2025 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Unit tests for the pluggable vector-store abstraction.

Covers the factory selection logic, the backend-neutral metadata adapters, and
the common insert contract using a mocked backend client (no real DB).
"""

import pytest

from src.core.vectorstores import (
    BaseVectorStore,
    get_vector_store,
    project_to_canonical,
    reset_vector_store,
)
from src.core.vectorstores.metadata import (
    CANONICAL_FIELDS,
    flatten_to_scalars,
)


# --------------------------- metadata primitives ---------------------------
def test_project_to_canonical_drops_non_canonical_keys():
    md = {"video_id": "v1", "shm": "seg1", "frame_id": "f1", "not_a_field": 1}
    out = project_to_canonical(md)
    assert out == {"video_id": "v1"}


def test_flatten_to_scalars_flattens_lists_and_dicts_drops_none():
    md = {
        "video_id": "v1",
        "tags": ["car", "road"],
        "crop_bbox": [1, 2, 3, 4],
        "fps": 30.0,
        "created_at": None,
        "date_time": {"a": 1},
    }
    out = flatten_to_scalars(md)
    assert out["tags"] == "car,road"
    assert out["crop_bbox"] == "1,2,3,4"
    assert out["fps"] == 30.0
    assert "created_at" not in out
    assert out["date_time"] == '{"a": 1}'


# --------------------------- backend clean_metadata ------------------------
def test_vdms_clean_metadata_projects_and_flattens():
    from src.core.vectorstores.vdms_store import VDMSVectorStore

    store = VDMSVectorStore(host="h", port="1", collection_name="c")
    md = {
        "video_id": "v1",
        "tags": ["car", "road"],
        "crop_bbox": [1, 2, 3, 4],
        "created_at": None,
    }
    out = store.clean_metadata(md)
    assert out["tags"] == "car,road"
    assert out["crop_bbox"] == "1,2,3,4"
    assert "created_at" not in out


def test_milvus_clean_metadata_preserves_lists_drops_none():
    from src.core.vectorstores.milvus_store import MilvusVectorStore

    store = MilvusVectorStore(uri="http://localhost:19530", collection_name="c")
    md = {"video_id": "v1", "tags": ["car"], "crop_bbox": [1, 2], "created_at": None}
    out = store.clean_metadata(md)
    assert out["tags"] == ["car"]
    assert out["crop_bbox"] == [1, 2]
    assert "created_at" not in out


def test_canonical_fields_present():
    for required in (
        "video_id",
        "timestamp",
        "tags",
        "crop_bbox",
        "detected_label",
        "frame_number",
        "fps",
        "video_url",
        "bucket_name",
    ):
        assert required in CANONICAL_FIELDS


def test_every_frame_metadata_field_is_canonical():
    """Guard against emitting a field the storage contract silently drops.

    ``FrameMetadata`` is what the pipeline actually produces per frame. Any
    field declared there but missing from :data:`CANONICAL_FIELDS` is computed
    and then thrown away by ``project_to_canonical`` before it reaches the
    vector store -- a silent data-loss bug rather than a visible failure. The
    only legitimate exclusion is the caller-metadata carrier key, which is
    flattened rather than persisted under its own name.
    """
    import dataclasses

    from src.core.embedding.embedding_helper import FrameMetadata
    from src.core.vectorstores.metadata import CUSTOM_METADATA_KEY

    declared = {f.name for f in dataclasses.fields(FrameMetadata)}
    dropped = declared - set(CANONICAL_FIELDS) - {CUSTOM_METADATA_KEY}
    assert not dropped, f"FrameMetadata fields would be silently dropped: {sorted(dropped)}"


@pytest.mark.parametrize("backend", ["vdms", "milvus"])
def test_external_correlation_fields_survive_storage(backend):
    """The stream-manager correlation fields must reach the vector store.

    These are the only fields that let a consumer match an embedding to a
    recording owned by another service, so losing them defeats the purpose of
    capturing them at all.
    """
    metadata = {
        "video_id": "stream-1",
        "bucket_name": "live-streams",
        "sensor_id": "front-door-cam",
        "capture_time": "2026-09-29T04:39:34.229365+00:00",
        "capture_time_source": "rtcp_sender_report",
        "media_owner": "self",
    }
    cleaned = _make_store(backend).clean_metadata(metadata)
    assert cleaned["sensor_id"] == "front-door-cam"
    assert cleaned["capture_time"] == "2026-09-29T04:39:34.229365+00:00"
    assert cleaned["capture_time_source"] == "rtcp_sender_report"
    assert cleaned["media_owner"] == "self"


def _make_store(backend):
    if backend == "vdms":
        from src.core.vectorstores.vdms_store import VDMSVectorStore

        return VDMSVectorStore(host="h", port="1", collection_name="c")
    from src.core.vectorstores.milvus_store import MilvusVectorStore

    return MilvusVectorStore(uri="http://localhost:19530", collection_name="c")


@pytest.mark.parametrize("backend", ["vdms", "milvus"])
def test_clean_metadata_drops_transient_keys(backend):
    store = _make_store(backend)
    md = {
        # canonical, retriever-critical fields that MUST survive
        "video_id": "v1",
        "frame_number": 7,
        "detected_label": "car",
        "tags": ["a"],
        "video_url": "http://multimodal-dataprep:8000/x",
        # transient pipeline plumbing that must be stripped before storage
        "shm": "seg1",
        "shape": [3, 224, 224],
        "dtype": "float32",
        "frame_id": "f1",
        "stream_id": "s1",
        "batch_id": 2,
        "enqueue_ts": 123.0,
    }
    out = store.clean_metadata(md)
    for keep in ("video_id", "frame_number", "detected_label", "tags", "video_url"):
        assert keep in out
    for drop in ("shm", "shape", "dtype", "frame_id", "stream_id", "batch_id", "enqueue_ts"):
        assert drop not in out


# --------------------------- factory selection -----------------------------
def test_factory_selects_vdms(monkeypatch):
    from src.common import settings
    from src.core.vectorstores.vdms_store import VDMSVectorStore

    monkeypatch.setattr(settings, "VECTORDB_BACKEND", "vdms")
    reset_vector_store()
    try:
        store = get_vector_store()
        assert isinstance(store, VDMSVectorStore)
        assert isinstance(store, BaseVectorStore)
        assert get_vector_store() is store  # cached singleton
    finally:
        reset_vector_store()


def test_factory_selects_milvus(monkeypatch):
    from src.common import settings
    from src.core.vectorstores.milvus_store import MilvusVectorStore

    monkeypatch.setattr(settings, "VECTORDB_BACKEND", "milvus")
    reset_vector_store()
    try:
        store = get_vector_store()
        assert isinstance(store, MilvusVectorStore)
    finally:
        reset_vector_store()


def test_factory_rejects_unknown_backend(monkeypatch):
    from src.common import settings

    monkeypatch.setattr(settings, "VECTORDB_BACKEND", "bogus")
    reset_vector_store()
    try:
        with pytest.raises(ValueError):
            get_vector_store()
    finally:
        reset_vector_store()


# --------------------------- insert contract (mocked) ----------------------
def test_vdms_add_embeddings_delegates_and_cleans(monkeypatch):
    from src.core.vectorstores.vdms_store import VDMSVectorStore

    store = VDMSVectorStore(host="h", port="1", collection_name="c")

    captured = {}

    class FakeVideoDB:
        def add_from(self, texts, embeddings, metadatas, ids, batch_size):
            captured["metadatas"] = metadatas
            captured["ids"] = ids
            return ids

        def check_and_update_properties(self):
            captured["updated"] = True

    # Bypass real connect()
    store.video_db = FakeVideoDB()
    monkeypatch.setattr(store, "connect", lambda: None)

    ids = store.add_embeddings(
        texts=["t1"],
        embeddings=[[0.1, 0.2]],
        metadatas=[{"video_id": "v1", "tags": ["a", "b"], "none_f": None}],
    )
    assert len(ids) == 1
    assert all(isinstance(i, str) for i in ids)
    # VDMS adapter flattened the list and dropped None
    assert captured["metadatas"][0]["tags"] == "a,b"
    assert "none_f" not in captured["metadatas"][0]
    assert captured["updated"] is True


def test_milvus_update_index_is_noop():
    from src.core.vectorstores.milvus_store import MilvusVectorStore

    store = MilvusVectorStore(uri="http://localhost:19530", collection_name="c")
    # Should not raise even though no connection exists.
    store.update_index()


def test_milvus_uri_resolution(monkeypatch):
    from src.common import settings
    from src.core.vectorstores.milvus_store import MilvusVectorStore

    monkeypatch.setattr(settings, "MILVUS_URI", "", raising=False)
    s = MilvusVectorStore(host="myhost", port="1234")
    assert s.uri == "http://myhost:1234"

    s2 = MilvusVectorStore(uri="http://explicit:9999")
    assert s2.uri == "http://explicit:9999"


# --------------------------- delete contract (mocked) ----------------------
def test_vdms_delete_embeddings_uses_constraints(monkeypatch):
    from src.core.vectorstores.vdms_store import VDMSVectorStore

    store = VDMSVectorStore(host="h", port="1", collection_name="c")
    queries = []

    class FakeClient:
        def query(self, q):
            queries.append(q)
            # First call deletes a batch, second reports nothing left.
            returned = 3 if len(queries) == 1 else 0
            return [{"FindDescriptor": {"returned": returned, "status": 0}}], []

    store.client = FakeClient()
    monkeypatch.setattr(store, "connect", lambda: None)
    index_updates = []
    monkeypatch.setattr(store, "update_index", lambda: index_updates.append(True))

    result = store.delete_embeddings("bucket-a", "video-1")

    # Real deleted count is now returned (batched delete loops until empty).
    assert result == 3
    # The delete must carry the _deletion keyword plus the match constraints,
    # target the collection's descriptor set, and be bounded by a limit.
    first = queries[0][0]["FindDescriptor"]
    assert first["set"] == "c"
    assert first["constraints"] == {
        "video_id": ["==", "video-1"],
        "bucket_name": ["==", "bucket-a"],
        "_deletion": ["==", 1],
    }
    assert first["results"]["limit"] >= 1
    # Looped until a batch returned 0.
    assert len(queries) == 2
    # Index persisted once after deletions.
    assert index_updates == [True]


def test_vdms_delete_embeddings_returns_zero_when_nothing_matches(monkeypatch):
    from src.core.vectorstores.vdms_store import VDMSVectorStore

    store = VDMSVectorStore(host="h", port="1", collection_name="c")

    class FakeClient:
        def query(self, q):
            return [{"FindDescriptor": {"entities": [], "returned": 0, "status": 0}}], []

    store.client = FakeClient()
    monkeypatch.setattr(store, "connect", lambda: None)
    monkeypatch.setattr(store, "update_index", lambda: None)

    # No descriptors matched -> 0 deleted, no index update needed.
    assert store.delete_embeddings("bucket-a", "missing") == 0


def test_vdms_delete_embeddings_raises_on_backend_failure(monkeypatch):
    """A FailedCommand (e.g. OutOfJournalSpace) must surface, not be swallowed."""
    from src.core.vectorstores.vdms_store import VDMSVectorStore

    store = VDMSVectorStore(host="h", port="1", collection_name="c")

    class FakeClient:
        def query(self, q):
            return [{"FailedCommand": "Transaction", "info": "OutOfJournalSpace"}], []

    store.client = FakeClient()
    monkeypatch.setattr(store, "connect", lambda: None)
    monkeypatch.setattr(store, "update_index", lambda: None)

    with pytest.raises(RuntimeError, match="OutOfJournalSpace"):
        store.delete_embeddings("bucket-a", "video-1")


@pytest.mark.parametrize(
    "descriptor, expected",
    [({"returned": 17, "status": 0}, 17), ({"entities": [], "returned": 0, "status": 0}, 0)],
)
def test_vdms_count_embeddings_uses_filtered_count_query(monkeypatch, descriptor, expected):
    from src.core.vectorstores.vdms_store import VDMSVectorStore

    store = VDMSVectorStore(host="h", port="1", collection_name="c")
    queries = []

    class FakeClient:
        def query(self, query):
            queries.append(query)
            return [{"FindDescriptor": descriptor}], []

    store.client = FakeClient()
    monkeypatch.setattr(store, "connect", lambda: None)

    assert store.count_embeddings("bucket-a", "video-1") == expected
    command = queries[0][0]["FindDescriptor"]
    assert command["set"] == "c"
    assert command["constraints"] == {
        "video_id": ["==", "video-1"],
        "bucket_name": ["==", "bucket-a"],
    }
    assert command["results"] == {"count": ""}


def test_vdms_count_embeddings_surfaces_backend_failure(monkeypatch):
    from src.core.vectorstores.vdms_store import VDMSVectorStore

    store = VDMSVectorStore(host="h", port="1", collection_name="c")

    class FakeClient:
        def query(self, _query):
            return [{"FailedCommand": "FindDescriptor", "info": "unavailable"}], []

    store.client = FakeClient()
    monkeypatch.setattr(store, "connect", lambda: None)

    with pytest.raises(RuntimeError, match="unavailable"):
        store.count_embeddings("bucket-a", "video-1")


def test_vdms_count_embeddings_rejects_unsuccessful_descriptor_response(monkeypatch):
    from src.core.vectorstores.vdms_store import VDMSVectorStore

    store = VDMSVectorStore(host="h", port="1", collection_name="c")

    class FakeClient:
        def query(self, _query):
            return [{"FindDescriptor": {"returned": 0, "status": -1}}], []

    store.client = FakeClient()
    monkeypatch.setattr(store, "connect", lambda: None)

    with pytest.raises(RuntimeError, match="no valid count"):
        store.count_embeddings("bucket-a", "video-1")


def test_milvus_count_embeddings_uses_safe_filter(monkeypatch):
    from src.core.vectorstores.milvus_store import MilvusVectorStore

    store = MilvusVectorStore(uri="http://localhost:19530", collection_name="c")
    captured = {}

    class FakeCollection:
        def query(self, expr, output_fields, consistency_level):
            captured["expr"] = expr
            captured["output_fields"] = output_fields
            captured["consistency_level"] = consistency_level
            return [{"count(*)": 23}]

    class FakeStore:
        col = FakeCollection()

    store.store = FakeStore()
    monkeypatch.setattr(store, "connect", lambda: None)

    assert store.count_embeddings("bucket-a", "video-1") == 23
    assert captured == {
        "expr": 'video_id == "video-1" and bucket_name == "bucket-a"',
        "output_fields": ["count(*)"],
        "consistency_level": "Strong",
    }


@pytest.mark.parametrize(
    "bucket, vid",
    [
        ('b"; drop', "v1"),
        ("b", 'v" or "1"=="1'),
        ("b", "v id"),
        ("", "v1"),
    ],
)
def test_milvus_count_embeddings_rejects_unsafe_identifiers(monkeypatch, bucket, vid):
    from src.core.vectorstores.milvus_store import MilvusVectorStore

    store = MilvusVectorStore(uri="http://localhost:19530", collection_name="c")

    class FakeStore:
        col = None

    store.store = FakeStore()
    monkeypatch.setattr(store, "connect", lambda: None)

    with pytest.raises(ValueError):
        store.count_embeddings(bucket, vid)


def test_milvus_delete_embeddings_builds_safe_expr(monkeypatch):
    from src.core.vectorstores.milvus_store import MilvusVectorStore

    store = MilvusVectorStore(uri="http://localhost:19530", collection_name="c")
    captured = {}

    class FakeStore:
        def delete(self, expr=None, **kwargs):
            captured["expr"] = expr
            return True

    store.store = FakeStore()
    monkeypatch.setattr(store, "connect", lambda: None)

    result = store.delete_embeddings("bucket-a", "video-1")
    assert result == -1
    assert captured["expr"] == 'video_id == "video-1" and bucket_name == "bucket-a"'


def test_milvus_delete_embeddings_reports_zero_on_failure(monkeypatch):
    from src.core.vectorstores.milvus_store import MilvusVectorStore

    store = MilvusVectorStore(uri="http://localhost:19530", collection_name="c")

    class FakeStore:
        def delete(self, expr=None, **kwargs):
            return False  # langchain_milvus signals failure/no-op via False

    store.store = FakeStore()
    monkeypatch.setattr(store, "connect", lambda: None)

    assert store.delete_embeddings("bucket-a", "video-1") == 0


@pytest.mark.parametrize(
    "bucket, vid",
    [
        ('b"; drop', "v1"),
        ("b", 'v" or "1"=="1'),
        ("b", "v id"),  # space is not allowed
        ("", "v1"),
    ],
)
def test_milvus_delete_embeddings_rejects_unsafe_identifiers(monkeypatch, bucket, vid):
    from src.core.vectorstores.milvus_store import MilvusVectorStore

    store = MilvusVectorStore(uri="http://localhost:19530", collection_name="c")

    class FakeStore:
        def delete(self, expr=None, **kwargs):  # pragma: no cover - must not run
            raise AssertionError("delete must not be called for unsafe identifiers")

    store.store = FakeStore()
    monkeypatch.setattr(store, "connect", lambda: None)

    with pytest.raises(ValueError):
        store.delete_embeddings(bucket, vid)


def test_vdms_update_metadata_batches_by_id_range(monkeypatch):
    import src.core.vectorstores.vdms_store as vdms_module
    from src.core.vectorstores.vdms_store import VDMSVectorStore

    monkeypatch.setattr(vdms_module, "_UPDATE_BATCH_SIZE", 2)
    store = VDMSVectorStore(host="h", port="1", collection_name="c")
    queries = []

    class FakeClient:
        def query(self, q):
            queries.append(q)
            if len(queries) == 1:
                ids = ["d", "a", "c", "b", "e"]
                entities = [{"langchain_id": i} for i in ids] + [{}]
                return [{"FindDescriptor": {"entities": entities, "status": 0}}], []
            return [{"FindDescriptor": {"status": 0}}, {"UpdateEntity": {"count": 2}}], []

    store.client = FakeClient()
    monkeypatch.setattr(store, "connect", lambda: None)
    index_updates = []
    monkeypatch.setattr(store, "update_index", lambda: index_updates.append(True))

    updated = store.update_embeddings_metadata("bucket-a", "video-1", {"tags": ["x", "y"]})

    assert updated == 6
    # Sorted ids updated in contiguous ranges: [a,b], [c,d], [e,e].
    ranges = [q[0]["FindDescriptor"]["constraints"]["langchain_id"] for q in queries[1:]]
    assert ranges == [[">=", "a", "<=", "b"], [">=", "c", "<=", "d"], [">=", "e", "<=", "e"]]
    first = queries[1]
    assert first[0]["FindDescriptor"]["constraints"]["video_id"] == ["==", "video-1"]
    assert first[0]["FindDescriptor"]["constraints"]["bucket_name"] == ["==", "bucket-a"]
    # Tags are flattened to the VDMS CSV representation used at ingest.
    assert first[1] == {"UpdateEntity": {"_ref": 1, "properties": {"tags": "x,y"}}}
    assert index_updates == [True]


def test_vdms_update_metadata_raises_on_backend_failure(monkeypatch):
    from src.core.vectorstores.vdms_store import VDMSVectorStore

    store = VDMSVectorStore(host="h", port="1", collection_name="c")
    calls = []

    class FakeClient:
        def query(self, q):
            calls.append(q)
            if len(calls) == 1:
                return [{"FindDescriptor": {"entities": [{"langchain_id": "a"}]}}], []
            return [{"FailedCommand": "Transaction", "info": "OutOfJournalSpace"}], []

    store.client = FakeClient()
    monkeypatch.setattr(store, "connect", lambda: None)
    monkeypatch.setattr(store, "update_index", lambda: None)

    with pytest.raises(RuntimeError, match="OutOfJournalSpace"):
        store.update_embeddings_metadata("bucket-a", "video-1", {"tags": ["x"]})


def test_milvus_update_metadata_partial_upserts_each_pk(monkeypatch):
    import src.core.vectorstores.milvus_store as milvus_module
    from src.core.vectorstores.milvus_store import MilvusVectorStore

    monkeypatch.setattr(milvus_module, "_UPDATE_BATCH_SIZE", 2)
    store = MilvusVectorStore(uri="http://localhost:19530", collection_name="c")
    captured = {"upserts": []}

    class FakeIterator:
        def __init__(self):
            self.pages = [[{"pk": 1}, {"pk": 2}], [{"pk": 3}], []]
            self.closed = False

        def next(self):
            return self.pages.pop(0)

        def close(self):
            self.closed = True

    class FakeClient:
        def query_iterator(self, collection, filter=None, output_fields=None, batch_size=None):
            captured["filter"] = filter
            captured["iterator"] = FakeIterator()
            return captured["iterator"]

        def upsert(self, collection, data=None, partial_update=False):
            captured["upserts"].append((data, partial_update))
            return {"upsert_count": len(data)}

    class FakeStore:
        client = FakeClient()
        _primary_field = "pk"

    store.store = FakeStore()
    monkeypatch.setattr(store, "connect", lambda: None)

    updated = store.update_embeddings_metadata("bucket-a", "video-1", {"tags": ["x"]})

    assert updated == 3
    assert captured["filter"] == 'video_id == "video-1" and bucket_name == "bucket-a"'
    assert captured["iterator"].closed
    # Lists are kept as-is for Milvus; only pk + changed fields are sent.
    assert captured["upserts"] == [
        ([{"pk": 1, "tags": ["x"]}, {"pk": 2, "tags": ["x"]}], True),
        ([{"pk": 3, "tags": ["x"]}], True),
    ]


def test_milvus_update_metadata_rejects_unsafe_identifiers(monkeypatch):
    from src.core.vectorstores.milvus_store import MilvusVectorStore

    store = MilvusVectorStore(uri="http://localhost:19530", collection_name="c")
    monkeypatch.setattr(store, "connect", lambda: None)

    with pytest.raises(ValueError):
        store.update_embeddings_metadata("b", 'v" or "1"=="1', {"tags": ["x"]})


# --------------------------- VDMS connection serialization -----------------
def test_vdms_lock_is_reentrant():
    """Nested serialized calls on one thread must not self-deadlock.

    Mirrors the real nesting (``add_embeddings`` -> ``connect`` and
    ``_delete_by_constraints`` -> ``update_index``), which relies on the lock
    being an ``RLock``.
    """
    from src.core.vectorstores.vdms_concurrency import serialize_vdms_calls

    @serialize_vdms_calls
    def inner():
        return "ok"

    @serialize_vdms_calls
    def outer():
        return inner()

    assert outer() == "ok"


def test_vdms_concurrent_insert_and_delete_are_serialized(monkeypatch):
    """A concurrent insert and delete must never interleave on the shared socket.

    Without serialization, ``add_from`` and ``FindDescriptor`` queries overlap on
    the single non-thread-safe ``VDMS_Client`` connection and desync its framing,
    which deadlocked the live-ingestion pipeline in production.
    """
    import threading
    import time

    from src.core.vectorstores.vdms_store import VDMSVectorStore

    store = VDMSVectorStore(host="h", port="1", collection_name="c")
    monkeypatch.setattr(store, "connect", lambda: None)
    monkeypatch.setattr(store, "update_index", lambda: None)

    active = 0
    max_active = 0
    meter = threading.Lock()

    def enter():
        nonlocal active, max_active
        with meter:
            active += 1
            max_active = max(max_active, active)

    def leave():
        nonlocal active
        with meter:
            active -= 1

    class FakeVideoDB:
        def add_from(self, texts, embeddings, metadatas, ids, batch_size):
            enter()
            time.sleep(0.02)
            leave()
            return ids

        def check_and_update_properties(self):
            pass

    class FakeClient:
        def query(self, q):
            enter()
            time.sleep(0.02)
            leave()
            # Report nothing left so the delete loop exits after one pass.
            return [{"FindDescriptor": {"returned": 0, "status": 0}}], []

    store.video_db = FakeVideoDB()
    store.client = FakeClient()

    errors: list = []

    def do_inserts():
        try:
            for _ in range(5):
                store.add_embeddings(
                    texts=["t"], embeddings=[[0.1, 0.2]], metadatas=[{"video_id": "v"}]
                )
        except Exception as exc:  # pragma: no cover - surfaces thread failure
            errors.append(exc)

    def do_deletes():
        try:
            for _ in range(5):
                store.delete_embeddings("bucket", "v")
        except Exception as exc:  # pragma: no cover - surfaces thread failure
            errors.append(exc)

    threads = [
        threading.Thread(target=do_inserts),
        threading.Thread(target=do_deletes),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, f"worker threads raised: {errors}"
    assert max_active == 1, f"VDMS calls overlapped (max concurrency {max_active})"
