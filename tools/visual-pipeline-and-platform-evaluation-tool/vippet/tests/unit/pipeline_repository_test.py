# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for the database access functions of pipelines."""

import asyncio
import unittest
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

import database
import pipeline_repository as repo
from graph import Graph
from internal_types import (
    InternalPipeline,
    InternalPipelineSource,
    InternalPipelineType,
    InternalVariant,
)
from orm_models import PipelineVariantRow
from tests.unit.db_test_utils import use_temp_database

_NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
_LATER = _NOW + timedelta(hours=1)


def _graph(sink: str = "fakesink") -> Graph:
    return Graph.from_dict(
        {
            "nodes": [
                {"id": "0", "type": "fakesrc", "data": {}},
                {"id": "1", "type": sink, "data": {"name": "out"}},
            ],
            "edges": [{"id": "0", "source": "0", "target": "1"}],
        }
    )


def _variant(variant_id: str, read_only: bool = False) -> InternalVariant:
    return InternalVariant(
        id=variant_id,
        name=variant_id.upper(),
        read_only=read_only,
        pipeline_graph=_graph(),
        pipeline_graph_simple=_graph(),
        created_at=_NOW,
        modified_at=_NOW,
    )


def _pipeline(pipeline_id: str, *variant_ids: str) -> InternalPipeline:
    return InternalPipeline(
        id=pipeline_id,
        name=f"{pipeline_id} name",
        description="description",
        source=InternalPipelineSource.USER_CREATED,
        type=InternalPipelineType.VISION,
        tags=["tag"],
        variants=[_variant(v) for v in variant_ids or ("cpu",)],
        thumbnail=None,
        created_at=_NOW,
        modified_at=_NOW,
    )


class PipelineRepositoryTest(unittest.TestCase):
    def setUp(self) -> None:
        use_temp_database(self)

    def _call(
        self, fn: Callable[..., Awaitable[Any]], *args: Any, **kwargs: Any
    ) -> Any:
        async def run() -> Any:
            assert database.async_session_maker is not None
            async with database.async_session_maker() as session:
                result = await fn(session, *args, **kwargs)
                await session.commit()
                return result

        return asyncio.run(run())

    def _variant_row_count(self) -> int:
        async def count(session: AsyncSession) -> int:
            return await session.scalar(select(func.count(PipelineVariantRow.pk))) or 0

        return self._call(count)

    def test_insert_then_get_round_trips(self) -> None:
        pipeline = _pipeline("first", "cpu", "gpu")

        self._call(repo.insert_pipeline, pipeline)

        self.assertEqual(self._call(repo.get_pipeline, "first"), pipeline)

    def test_get_missing_returns_none(self) -> None:
        self.assertIsNone(self._call(repo.get_pipeline, "missing"))

    def test_list_keeps_insertion_order(self) -> None:
        self._call(repo.insert_pipeline, _pipeline("b"))
        self._call(repo.insert_pipeline, _pipeline("a"))
        self._call(repo.insert_pipeline, _pipeline("c"))

        self.assertEqual(
            [p.id for p in self._call(repo.list_pipelines)], ["b", "a", "c"]
        )
        self.assertEqual(self._call(repo.list_pipeline_ids), ["b", "a", "c"])

    def test_update_fields_changes_only_given_fields(self) -> None:
        self._call(repo.insert_pipeline, _pipeline("first"))

        updated = self._call(
            repo.update_pipeline_fields,
            "first",
            name="renamed",
            description=None,
            tags=["new"],
            modified_at=_LATER,
        )

        stored = self._call(repo.get_pipeline, "first")
        self.assertEqual(updated, stored)
        self.assertEqual(stored.name, "renamed")
        self.assertEqual(stored.description, "description")
        self.assertEqual(stored.tags, ["new"])
        self.assertEqual(stored.modified_at, _LATER)
        self.assertEqual(stored.created_at, _NOW)

    def test_update_fields_of_missing_pipeline_returns_none(self) -> None:
        self.assertIsNone(
            self._call(
                repo.update_pipeline_fields,
                "missing",
                name="x",
                description=None,
                tags=None,
                modified_at=_LATER,
            )
        )

    def test_delete_removes_pipeline_and_variants(self) -> None:
        self._call(repo.insert_pipeline, _pipeline("first", "cpu", "gpu"))

        self.assertTrue(self._call(repo.delete_pipeline, "first"))

        self.assertIsNone(self._call(repo.get_pipeline, "first"))
        self.assertEqual(self._variant_row_count(), 0)

    def test_delete_missing_returns_false(self) -> None:
        self.assertFalse(self._call(repo.delete_pipeline, "missing"))

    def test_insert_variant_appends_last(self) -> None:
        self._call(repo.insert_pipeline, _pipeline("first", "gpu"))

        self._call(repo.insert_variant, "first", _variant("cpu"))

        stored = self._call(repo.get_pipeline, "first")
        self.assertEqual([v.id for v in stored.variants], ["gpu", "cpu"])
        self.assertEqual(stored.variants[1], _variant("cpu"))

    def test_insert_variant_into_missing_pipeline_raises(self) -> None:
        with self.assertRaises(ValueError):
            self._call(repo.insert_variant, "missing", _variant("cpu"))

    def test_update_variant_stores_all_fields(self) -> None:
        self._call(repo.insert_pipeline, _pipeline("first", "cpu", "gpu"))
        changed = _variant("cpu")
        changed.name = "Renamed"
        changed.pipeline_graph = _graph("filesink")
        changed.pipeline_graph_simple = _graph("filesink")
        changed.modified_at = _LATER

        self._call(repo.update_variant, "first", changed)

        stored = self._call(repo.get_pipeline, "first")
        self.assertEqual(stored.variants[0], changed)
        self.assertEqual(stored.variants[1], _variant("gpu"))

    def test_update_missing_variant_raises(self) -> None:
        self._call(repo.insert_pipeline, _pipeline("first", "cpu"))

        with self.assertRaises(ValueError):
            self._call(repo.update_variant, "first", _variant("npu"))

    def test_delete_variant(self) -> None:
        self._call(repo.insert_pipeline, _pipeline("first", "cpu", "gpu"))

        self.assertTrue(self._call(repo.delete_variant, "first", "cpu"))
        self.assertFalse(self._call(repo.delete_variant, "first", "cpu"))
        self.assertFalse(self._call(repo.delete_variant, "missing", "gpu"))

        stored = self._call(repo.get_pipeline, "first")
        self.assertEqual([v.id for v in stored.variants], ["gpu"])
        self.assertEqual(self._variant_row_count(), 1)


if __name__ == "__main__":
    unittest.main()
