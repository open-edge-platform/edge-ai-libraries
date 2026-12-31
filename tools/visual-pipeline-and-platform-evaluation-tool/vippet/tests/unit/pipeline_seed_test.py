# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for the insert-only seed of predefined pipelines and its row codec."""

import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from sqlalchemy import select

import database
from db_seed import seed_predefined_pipelines
from graph import Graph
from internal_types import (
    InternalPipeline,
    InternalPipelineSource,
    InternalPipelineType,
    InternalVariant,
)
from orm_models import PipelineRow
from pipeline_codec import pipeline_to_row, row_to_pipeline

_NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


def _graph(sink: str = "fakesink", cpu_pinning: list[int] | None = None) -> Graph:
    return Graph.from_dict(
        {
            "nodes": [
                {"id": "0", "type": "fakesrc", "data": {}},
                {"id": "1", "type": sink, "data": {"name": "out"}},
            ],
            "edges": [{"id": "0", "source": "0", "target": "1"}],
            "cpu_pinning": cpu_pinning or [],
        }
    )


def _variant(variant_id: str, graph: Graph | None = None) -> InternalVariant:
    return InternalVariant(
        id=variant_id,
        name=variant_id.upper(),
        read_only=True,
        pipeline_graph=graph or _graph(),
        pipeline_graph_simple=_graph(),
        created_at=_NOW,
        modified_at=_NOW,
    )


def _pipeline(
    pipeline_id: str,
    variants: list[InternalVariant] | None = None,
    description: str = "original",
    source: InternalPipelineSource = InternalPipelineSource.PREDEFINED,
) -> InternalPipeline:
    return InternalPipeline(
        id=pipeline_id,
        name=pipeline_id,
        description=description,
        source=source,
        type=InternalPipelineType.VISION,
        tags=["detection"],
        variants=variants or [_variant("cpu"), _variant("gpu")],
        thumbnail="data:image/png;base64,AAAA",
        created_at=_NOW,
        modified_at=_NOW,
    )


class SeedPredefinedPipelinesTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmpdir = tempfile.mkdtemp(prefix="vippet-seed-db-")
        self._orig_database_url = database.DATABASE_URL
        database.DATABASE_URL = (
            f"sqlite+aiosqlite:///{os.path.join(self._tmpdir, 'test.db')}"
        )
        self._orig_seed = os.environ.get("DB_SEED_ON_STARTUP")
        os.environ["DB_SEED_ON_STARTUP"] = "false"
        await database.init_db()
        os.environ["DB_SEED_ON_STARTUP"] = "true"

    async def asyncTearDown(self) -> None:
        await database.close_db()
        database.DATABASE_URL = self._orig_database_url
        if self._orig_seed is None:
            os.environ.pop("DB_SEED_ON_STARTUP", None)
        else:
            os.environ["DB_SEED_ON_STARTUP"] = self._orig_seed
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    async def _seed(self, *pipelines: InternalPipeline) -> int:
        with patch("db_seed.parse_predefined_pipelines", return_value=list(pipelines)):
            return await seed_predefined_pipelines(database.async_session_maker)

    async def _stored(self) -> dict[str, InternalPipeline]:
        async with database.async_session_maker() as session:
            rows = await session.scalars(select(PipelineRow).order_by(PipelineRow.pk))
            return {row.id: row_to_pipeline(row) for row in rows}

    async def test_first_seed_inserts_all(self) -> None:
        inserted = await self._seed(_pipeline("first"), _pipeline("second"))

        stored = await self._stored()
        self.assertEqual(inserted, 2)
        self.assertEqual(list(stored), ["first", "second"])
        self.assertEqual([v.id for v in stored["first"].variants], ["cpu", "gpu"])

    async def test_second_seed_with_changed_definition_changes_nothing(self) -> None:
        await self._seed(_pipeline("first"))
        before = await self._stored()

        changed = _pipeline(
            "first",
            variants=[_variant("cpu", _graph("filesink")), _variant("gpu")],
            description="changed",
        )
        changed.modified_at = datetime.now(timezone.utc)
        inserted = await self._seed(changed)

        self.assertEqual(inserted, 0)
        self.assertEqual(await self._stored(), before)

    async def test_new_pipeline_added_on_later_seed(self) -> None:
        await self._seed(_pipeline("first"))

        inserted = await self._seed(_pipeline("first"), _pipeline("second"))

        self.assertEqual(inserted, 1)
        self.assertEqual(list(await self._stored()), ["first", "second"])

    async def test_new_variant_in_yaml_not_added_to_existing_pipeline(self) -> None:
        await self._seed(_pipeline("first"))

        await self._seed(
            _pipeline(
                "first", variants=[_variant("cpu"), _variant("gpu"), _variant("npu")]
            )
        )

        stored = await self._stored()
        self.assertEqual([v.id for v in stored["first"].variants], ["cpu", "gpu"])

    async def test_existing_user_pipeline_with_same_id_is_kept_and_warned(
        self,
    ) -> None:
        async with database.async_session_maker() as session:
            session.add(
                pipeline_to_row(
                    _pipeline(
                        "first",
                        description="mine",
                        source=InternalPipelineSource.USER_CREATED,
                    )
                )
            )
            await session.commit()

        with self.assertLogs(level="WARNING") as logs:
            inserted = await self._seed(_pipeline("first"))

        self.assertEqual(inserted, 0)
        self.assertEqual((await self._stored())["first"].description, "mine")
        self.assertIn("first", logs.output[0])

    async def test_seed_disabled_by_environment(self) -> None:
        os.environ["DB_SEED_ON_STARTUP"] = "false"

        inserted = await self._seed(_pipeline("first"))

        self.assertEqual(inserted, 0)
        self.assertEqual(await self._stored(), {})

    async def test_codec_round_trip(self) -> None:
        original = _pipeline(
            "first", variants=[_variant("cpu", _graph(cpu_pinning=[0, 1]))]
        )
        async with database.async_session_maker() as session:
            session.add(pipeline_to_row(original))
            await session.commit()

        restored = (await self._stored())["first"]

        graph = restored.variants[0].pipeline_graph
        self.assertEqual(graph.to_dict(), original.variants[0].pipeline_graph.to_dict())
        self.assertEqual(graph.cpu_pinning, [0, 1])
        self.assertEqual(restored.thumbnail, original.thumbnail)
        self.assertEqual(restored, original)


if __name__ == "__main__":
    unittest.main()
