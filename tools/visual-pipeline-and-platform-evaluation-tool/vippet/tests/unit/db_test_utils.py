# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Temp-file SQLite database for unit tests of code that reads the database."""

import asyncio
import os
import shutil
import tempfile
import unittest

import database
from db_seed import seed_predefined_pipelines
from internal_types import InternalPipeline
from pipeline_codec import pipeline_to_row


class TempDatabase:
    """
    Fresh temp-file SQLite database installed into the ``database`` module.

    Synchronous on purpose: managers reach the database with ``asyncio.run``,
    which cannot run inside the loop of an ``IsolatedAsyncioTestCase``.
    """

    def start(self) -> None:
        self._tmpdir = tempfile.mkdtemp(prefix="vippet-test-db-")
        self._saved_database = (
            database.DATABASE_URL,
            database.engine,
            database.async_session_maker,
        )
        self._saved_seed = os.environ.get("DB_SEED_ON_STARTUP")
        database.DATABASE_URL = (
            f"sqlite+aiosqlite:///{os.path.join(self._tmpdir, 'test.db')}"
        )
        os.environ["DB_SEED_ON_STARTUP"] = "false"
        try:
            asyncio.run(database.init_db())
        except BaseException:
            self.stop()
            raise

    def stop(self) -> None:
        asyncio.run(database.close_db())
        (
            database.DATABASE_URL,
            database.engine,
            database.async_session_maker,
        ) = self._saved_database
        if self._saved_seed is None:
            os.environ.pop("DB_SEED_ON_STARTUP", None)
        else:
            os.environ["DB_SEED_ON_STARTUP"] = self._saved_seed
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def seed_predefined_pipelines(self) -> int:
        """Seed the built-in pipelines from the YAML files, as at startup."""
        os.environ["DB_SEED_ON_STARTUP"] = "true"
        try:
            return asyncio.run(seed_predefined_pipelines(database.async_session_maker))
        finally:
            os.environ["DB_SEED_ON_STARTUP"] = "false"

    def insert_pipelines(self, *pipelines: InternalPipeline) -> None:
        asyncio.run(_insert_pipelines(pipelines))


async def _insert_pipelines(pipelines: tuple[InternalPipeline, ...]) -> None:
    assert database.async_session_maker is not None
    async with database.async_session_maker() as session:
        session.add_all(pipeline_to_row(pipeline) for pipeline in pipelines)
        await session.commit()


def use_temp_database(test: unittest.TestCase) -> TempDatabase:
    """Start a temp database for one test and stop it in the test's cleanup."""
    db = TempDatabase()
    db.start()
    test.addCleanup(db.stop)
    return db
