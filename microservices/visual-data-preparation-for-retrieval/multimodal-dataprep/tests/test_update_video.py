# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Endpoint tests for ``PATCH /media/{bucket}/{video_id}`` (tags update)."""

from http import HTTPStatus

import pytest

import src.endpoints.video_management.update_video as update_module


class FakeVectorStore:
    def __init__(self, updated=5, fail=None):
        self.calls = []
        self._updated = updated
        self._fail = fail

    def update_embeddings_metadata(self, bucket_name, video_id, metadata):
        self.calls.append((bucket_name, video_id, metadata))
        if self._fail:
            raise self._fail
        return self._updated


@pytest.fixture
def wire(monkeypatch):
    def _install(vector_store):
        monkeypatch.setattr(update_module, "get_vector_store", lambda: vector_store)

    return _install


def test_update_tags_replaces_tags_on_embeddings(test_client, wire):
    vs = FakeVectorStore(updated=12)
    wire(vs)

    resp = test_client.patch(
        "/media/bucket1/vid1", json={"tags": [" gate ", "night", "gate", ""]}
    )

    assert resp.status_code == HTTPStatus.OK
    assert resp.json()["updated_embeddings"] == 12
    # Trimmed, de-duplicated (order kept) and blanks dropped.
    assert vs.calls == [("bucket1", "vid1", {"tags": ["gate", "night"]})]


def test_update_empty_tags_clears_them(test_client, wire):
    vs = FakeVectorStore()
    wire(vs)

    resp = test_client.patch("/media/bucket1/vid1", json={"tags": []})

    assert resp.status_code == HTTPStatus.OK
    assert vs.calls == [("bucket1", "vid1", {"tags": []})]


def test_update_without_embeddings_returns_404(test_client, wire):
    wire(FakeVectorStore(updated=0))

    resp = test_client.patch("/media/bucket1/vid1", json={"tags": ["a"]})

    assert resp.status_code == HTTPStatus.NOT_FOUND


def test_update_vector_db_failure_returns_502(test_client, wire):
    wire(FakeVectorStore(fail=RuntimeError("OutOfJournalSpace")))

    resp = test_client.patch("/media/bucket1/vid1", json={"tags": ["a"]})

    assert resp.status_code == HTTPStatus.BAD_GATEWAY


def test_update_unsafe_identifier_returns_400(test_client, wire):
    wire(FakeVectorStore(fail=ValueError("Unsafe video_id")))

    resp = test_client.patch("/media/bucket1/vid1", json={"tags": ["a"]})

    assert resp.status_code == HTTPStatus.BAD_REQUEST


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"tags": "not-a-list"},
        {"tags": ["a"], "video_name": "renamed.mp4"},
        {"tags": ["x" * 257]},
        {"tags": [str(i) for i in range(101)]},
    ],
)
def test_update_rejects_invalid_body(test_client, wire, body):
    vs = FakeVectorStore()
    wire(vs)

    resp = test_client.patch("/media/bucket1/vid1", json=body)

    assert resp.status_code in (HTTPStatus.BAD_REQUEST, HTTPStatus.UNPROCESSABLE_ENTITY)
    assert vs.calls == []
