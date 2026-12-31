# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for the pipeline and job tables in ``orm_models``."""

import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone

from sqlalchemy import func, inspect, select
from sqlalchemy.exc import IntegrityError

import database
from orm_models import Metadata, PipelineRow, PipelineVariantRow


def _variant(variant_id: str) -> PipelineVariantRow:
    now = datetime.now(timezone.utc)
    return PipelineVariantRow(
        id=variant_id,
        name=variant_id.upper(),
        read_only=False,
        pipeline_graph={"nodes": [], "edges": []},
        pipeline_graph_simple={"nodes": [], "edges": []},
        created_at=now,
        modified_at=now,
    )


def _pipeline(pipeline_id: str, variant_ids: list[str]) -> PipelineRow:
    now = datetime.now(timezone.utc)
    return PipelineRow(
        id=pipeline_id,
        name=pipeline_id,
        description="test pipeline",
        source="USER_CREATED",
        type="DLSTREAMER",
        tags=["detection"],
        thumbnail=None,
        created_at=now,
        modified_at=now,
        variants=[_variant(variant_id) for variant_id in variant_ids],
    )


class OrmTablesTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmpdir = tempfile.mkdtemp(prefix="vippet-orm-db-")
        self._orig_database_url = database.DATABASE_URL
        database.DATABASE_URL = (
            f"sqlite+aiosqlite:///{os.path.join(self._tmpdir, 'test.db')}"
        )
        self._orig_seed = os.environ.get("DB_SEED_ON_STARTUP")
        os.environ["DB_SEED_ON_STARTUP"] = "false"
        await database.init_db()

    async def asyncTearDown(self) -> None:
        await database.close_db()
        database.DATABASE_URL = self._orig_database_url
        if self._orig_seed is None:
            os.environ.pop("DB_SEED_ON_STARTUP", None)
        else:
            os.environ["DB_SEED_ON_STARTUP"] = self._orig_seed
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    async def _save(self, *pipelines: PipelineRow) -> None:
        async with database.async_session_maker() as session:
            session.add_all(pipelines)
            await session.commit()

    async def test_tables_created(self) -> None:
        async with database.engine.connect() as conn:
            tables = await conn.run_sync(
                lambda sync_conn: inspect(sync_conn).get_table_names()
            )

        self.assertLessEqual({"pipelines", "pipeline_variants", "jobs"}, set(tables))

    async def test_variant_id_unique_per_pipeline(self) -> None:
        with self.assertRaises(IntegrityError):
            await self._save(_pipeline("duplicated", ["cpu", "cpu"]))

        await self._save(_pipeline("first", ["cpu"]), _pipeline("second", ["cpu"]))

    async def test_delete_pipeline_cascades_variants(self) -> None:
        await self._save(_pipeline("doomed", ["cpu", "gpu"]))

        async with database.async_session_maker() as session:
            row = await session.scalar(select(PipelineRow))
            await session.delete(row)
            await session.commit()

        async with database.async_session_maker() as session:
            remaining = await session.scalar(
                select(func.count()).select_from(PipelineVariantRow)
            )
        self.assertEqual(remaining, 0)

    async def test_schema_version_is_5(self) -> None:
        async with database.async_session_maker() as session:
            version = await session.scalar(select(Metadata.db_schema_version))

        self.assertEqual(version, 5)


if __name__ == "__main__":
    unittest.main()
