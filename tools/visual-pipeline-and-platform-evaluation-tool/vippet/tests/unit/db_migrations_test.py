# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Tests for the Alembic migrations of the ViPPET database.

Two seams are covered:

* Alembic's public API (merge guard): the migration history has one head,
  migrations round-trip, and the schema they build matches the ORM models.
* ``database.init_db()``: how startup migrates, adopts, backs up and
  recreates, or refuses existing databases.
"""

import logging
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, inspect, select

import database
import orm_models  # noqa: F401  # registers ORM tables on Base.metadata
from database import Base
from orm_models import BenchmarkSuite

VIPPET_DIR = Path(__file__).resolve().parents[2]


def _alembic_config() -> Config:
    return Config(str(VIPPET_DIR / "alembic.ini"))


def _head() -> str:
    head = ScriptDirectory.from_config(_alembic_config()).get_current_head()
    assert head is not None
    return head


def _upgrade(engine: Engine, revision: str = "head") -> None:
    cfg = _alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, revision)


def _downgrade(engine: Engine, revision: str) -> None:
    cfg = _alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, revision)


class _TempDbTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = Path(tempfile.mkdtemp(prefix="vippet-db-migrations-"))
        self.engine = create_engine(f"sqlite:///{self.tmpdir / 'app.db'}")

    def tearDown(self) -> None:
        self.engine.dispose()
        shutil.rmtree(self.tmpdir, ignore_errors=True)


class TestMigrationHistory(_TempDbTestCase):
    """Merge guard: blocks ORM changes without a migration, and branched history."""

    def test_migrations_match_orm_models(self) -> None:
        _upgrade(self.engine)

        with self.engine.connect() as conn:
            context = MigrationContext.configure(
                conn, opts={"compare_type": True, "render_as_batch": True}
            )
            diff = compare_metadata(context, Base.metadata)

        self.assertEqual(
            diff,
            [],
            "ORM models differ from the schema built by the migrations. "
            'Run `make db-migration NAME="<what changed>"` and commit the result.',
        )

    def test_history_has_a_single_head(self) -> None:
        heads = ScriptDirectory.from_config(_alembic_config()).get_heads()

        self.assertEqual(
            len(heads),
            1,
            f"Migration history has several heads {heads}. "
            "Rebase your migration onto the current head (set its down_revision).",
        )

    def test_migrations_round_trip(self) -> None:
        _upgrade(self.engine)
        _downgrade(self.engine, "base")

        with self.engine.connect() as conn:
            self.assertEqual(set(inspect(conn).get_table_names()), {"alembic_version"})

        _upgrade(self.engine)

        with self.engine.connect() as conn:
            self.assertIn("benchmark_suites", inspect(conn).get_table_names())


class _InitDbTestCase(unittest.IsolatedAsyncioTestCase):
    """Points database.DATABASE_URL at a temp SQLite file, seeding off."""

    async def asyncSetUp(self) -> None:
        self.tmpdir = Path(tempfile.mkdtemp(prefix="vippet-init-db-"))
        # Cleanups run last-in first-out, so this one runs after all others.
        self.addCleanup(shutil.rmtree, self.tmpdir, ignore_errors=True)
        self.db_path = self.tmpdir / "app.db"
        self._orig_url = database.DATABASE_URL
        database.DATABASE_URL = f"sqlite+aiosqlite:///{self.db_path}"
        self._orig_seed = os.environ.get("DB_SEED_ON_STARTUP")
        os.environ["DB_SEED_ON_STARTUP"] = "false"

    async def asyncTearDown(self) -> None:
        await database.close_db()
        database.DATABASE_URL = self._orig_url
        if self._orig_seed is None:
            os.environ.pop("DB_SEED_ON_STARTUP", None)
        else:
            os.environ["DB_SEED_ON_STARTUP"] = self._orig_seed

    async def _restart(self) -> None:
        await database.close_db()
        await database.init_db()

    def _sync_engine(self, path: Path | None = None) -> Engine:
        engine = create_engine(f"sqlite:///{path or self.db_path}")
        self.addCleanup(engine.dispose)
        return engine

    def _revision(self, path: Path | None = None) -> str | None:
        with self._sync_engine(path).connect() as conn:
            return MigrationContext.configure(conn).get_current_revision()

    def _tables(self, path: Path | None = None) -> set[str]:
        with self._sync_engine(path).connect() as conn:
            return set(inspect(conn).get_table_names())

    def _files(self, pattern: str) -> list[Path]:
        return sorted(self.tmpdir.glob(pattern))


class TestInitDbFreshDatabase(_InitDbTestCase):
    async def test_fresh_database_is_created_at_head(self) -> None:
        await database.init_db()

        self.assertEqual(self._revision(), _head())
        self.assertIn("benchmark_suites", self._tables())
        self.assertNotIn("metadata", self._tables())
        self.assertEqual(self._files("app.db.*"), [])

    async def test_restart_at_head_keeps_data_and_makes_no_copies(self) -> None:
        await database.init_db()
        assert database.async_session_maker is not None
        async with database.async_session_maker() as session:
            session.add(_suite("kept"))
            await session.commit()

        await self._restart()

        assert database.async_session_maker is not None
        async with database.async_session_maker() as session:
            slugs = (await session.scalars(select(BenchmarkSuite.slug))).all()
        self.assertEqual(slugs, ["kept"])
        self.assertEqual(self._files("app.db.*"), [])

    async def test_in_memory_database_keeps_schema_across_sessions(self) -> None:
        database.DATABASE_URL = "sqlite+aiosqlite:///:memory:"

        await database.init_db()

        assert database.async_session_maker is not None
        async with database.async_session_maker() as session:
            session.add(_suite("in-memory"))
            await session.commit()
        async with database.async_session_maker() as session:
            slugs = (await session.scalars(select(BenchmarkSuite.slug))).all()
        self.assertEqual(slugs, ["in-memory"])
        self.assertEqual(list(self.tmpdir.iterdir()), [], "no files or backups")

    async def test_unwritable_database_directory_fails_clearly(self) -> None:
        if os.geteuid() == 0:
            self.skipTest("root can write to read-only directories")
        read_only = self.tmpdir / "read-only"
        read_only.mkdir(mode=0o500)
        self.addCleanup(read_only.chmod, 0o700)
        database.DATABASE_URL = f"sqlite+aiosqlite:///{read_only / 'app.db'}"

        with self.assertRaises(PermissionError) as ctx:
            await database.init_db()

        self.assertIn(str(read_only), str(ctx.exception))

    async def test_migration_logs_reach_app_logging_unchanged(self) -> None:
        root = logging.getLogger()
        handlers_before = list(root.handlers)
        level_before = root.level

        with self.assertLogs("alembic.runtime.migration", logging.INFO) as logs:
            await database.init_db()

        self.assertTrue(any("Running upgrade" in m for m in logs.output), logs.output)
        self.assertEqual(root.handlers, handlers_before)
        self.assertEqual(root.level, level_before)


def _suite(slug: str) -> BenchmarkSuite:
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    return BenchmarkSuite(
        slug=slug, name=slug, description="", created_at=now, last_run_at=now
    )


# Head revision of every ViPPET release since migrations were introduced.
# At release time, add "<release>": "<head revision>" (see the release
# checklist in docs/user-guide/developer-guide/contributing/database-migrations.md).
RELEASE_REVISIONS = {
    "2026.3": "2026_3_baseline",
}

# Database created by the release-2026.3.0 code (create_all, no Alembic).
RELEASE_2026_3_DUMP = Path(__file__).parent / "fixtures" / "db" / "release-2026.3.sql"

Rows = dict[str, list[dict[str, Any]]]


def _load_dump(path: Path, dump: Path = RELEASE_2026_3_DUMP) -> None:
    with sqlite3.connect(path) as conn:
        conn.executescript(dump.read_text())
    conn.close()


def _read_rows(path: Path, skip: set[str] | None = None) -> Rows:
    """Every row of every table, as raw SQLite values, ordered by id."""
    skip = (skip or set()) | {"alembic_version", "metadata"}
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
                " AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        return {
            t: [dict(r) for r in conn.execute(f'SELECT * FROM "{t}" ORDER BY id')]
            for t in tables
            if t not in skip
        }
    finally:
        conn.close()


def _insert_rows(path: Path, rows: Rows) -> None:
    """Insert rows, keeping only the columns the database has."""
    conn = sqlite3.connect(path)
    try:
        for table, table_rows in rows.items():
            columns = {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')}
            for row in table_rows:
                kept = {k: v for k, v in row.items() if k in columns}
                names = ", ".join(f'"{k}"' for k in kept)
                marks = ", ".join("?" for _ in kept)
                conn.execute(
                    f'INSERT INTO "{table}" ({names}) VALUES ({marks})',
                    list(kept.values()),
                )
        conn.commit()
    finally:
        conn.close()


class TestInitDbExistingDatabase(_InitDbTestCase):
    def assertRowsKept(self, before: Rows, after: Rows) -> None:
        """Every row from before is still there with the same values."""
        for table, rows in before.items():
            self.assertIn(table, after)
            after_by_id = {r["id"]: r for r in after[table]}
            for row in rows:
                kept = after_by_id.get(row["id"])
                self.assertIsNotNone(kept, f"{table} row {row['id']} lost")
                assert kept is not None
                for column, value in row.items():
                    if column in kept:
                        self.assertEqual(kept[column], value, f"{table}.{column}")

    async def test_release_2026_3_database_is_adopted_with_its_data(self) -> None:
        _load_dump(self.db_path)
        before = _read_rows(self.db_path)

        await database.init_db()

        self.assertEqual(self._revision(), _head())
        self.assertNotIn("metadata", self._tables())
        self.assertRowsKept(before, _read_rows(self.db_path))
        self.assertEqual(self._files("app.db.bak-*"), [])
        with self._sync_engine().connect() as conn:
            context = MigrationContext.configure(
                conn, opts={"compare_type": True, "render_as_batch": True}
            )
            self.assertEqual(compare_metadata(context, Base.metadata), [])
            # 2026.3 created unnamed constraints; they now have stable names.
            insp = inspect(conn)
            self.assertEqual(
                insp.get_unique_constraints("benchmark_suite_runs")[0]["name"],
                "uq_benchmark_suite_runs_job_id",
            )
            self.assertEqual(insp.get_pk_constraint("models")["name"], "pk_models")
            self.assertEqual(
                [fk["name"] for fk in insp.get_foreign_keys("model_variants")],
                ["fk_model_variants_model_id_models"],
            )

    async def test_release_2026_3_custom_models_and_runs_are_readable(self) -> None:
        _load_dump(self.db_path)

        await database.init_db()

        assert database.async_session_maker is not None
        async with database.async_session_maker() as session:
            custom = await session.scalar(
                select(orm_models.Model).where(orm_models.Model.is_custom)
            )
            assert custom is not None
            variants = (
                await session.scalars(
                    select(orm_models.ModelVariant.precision)
                    .where(orm_models.ModelVariant.model_id == custom.id)
                    .order_by(orm_models.ModelVariant.precision)
                )
            ).all()
            run = await session.scalar(select(orm_models.BenchmarkTestCaseRun))
        self.assertEqual(custom.name, "my-custom-detector")
        self.assertEqual(
            custom.download_request,
            {"hub": "huggingface", "name": "acme/my-custom-detector"},
        )
        self.assertEqual(variants, ["FP32", "INT8"])
        assert run is not None
        self.assertEqual(run.latency_avg_ms, 33.3)
        self.assertEqual(run.metrics, '{"fps": [30.0, 30.1]}')

    async def test_each_release_upgrades_to_head_with_its_data(self) -> None:
        sample_rows = _read_rows(self._dump_copy())
        for release, revision in RELEASE_REVISIONS.items():
            with self.subTest(release=release):
                db_path = self.tmpdir / f"release-{release}.db"
                database.DATABASE_URL = f"sqlite+aiosqlite:///{db_path}"
                _upgrade(self._sync_engine(db_path), revision)
                _insert_rows(db_path, sample_rows)
                before = _read_rows(db_path)

                await self._restart()

                self.assertEqual(self._revision(db_path), _head())
                self.assertRowsKept(before, _read_rows(db_path))

    async def test_successful_migration_keeps_its_copy(self) -> None:
        # The copy is at the old revision with the old rows, so it was taken
        # before the upgrade.
        _upgrade(self._sync_engine(), "2026_3_baseline")
        _insert_rows(self.db_path, _read_rows(self._dump_copy()))
        before = _read_rows(self.db_path)

        with self.assertLogs(level=logging.INFO) as logs:
            await database.init_db()

        self.assertEqual(self._revision(), _head())
        copies = self._files("app.db.pre-*")
        self.assertEqual(len(copies), 1, copies)
        self.assertEqual(self._revision(copies[0]), "2026_3_baseline")
        self.assertEqual(_read_rows(copies[0]), before)
        infos = [r.getMessage() for r in logs.records if r.levelno == logging.INFO]
        self.assertTrue(
            any("Migration succeeded" in m and str(copies[0]) in m for m in infos),
            infos,
        )

    def _dump_copy(self) -> Path:
        """A 2026.3 database outside self.tmpdir's app.db* names."""
        path = self.tmpdir / "fixture-2026.3.db"
        if not path.exists():
            _load_dump(path)
        return path


class TestInitDbIncompatibleDatabase(_InitDbTestCase):
    """Databases that cannot be migrated are backed up and recreated."""

    def assertBackedUpAndRecreated(
        self, reason: str, logs: list[logging.LogRecord], level: int
    ) -> Path:
        backups = self._files(f"app.db.bak-*-{reason}")
        self.assertEqual(len(backups), 1, sorted(self.tmpdir.iterdir()))
        backup = backups[0]
        # The fresh database is at head and holds none of the old rows.
        self.assertEqual(self._revision(), _head())
        self.assertEqual(_read_rows(self.db_path)["benchmark_suites"], [])
        # The log names the backup and how to restore it.
        messages = [r.getMessage() for r in logs if r.levelno == level]
        self.assertTrue(any(str(backup) in m for m in messages), messages)
        self.assertTrue(any("restore" in m.lower() for m in messages), messages)
        return backup

    async def _init_db_logs(self) -> list[logging.LogRecord]:
        with self.assertLogs(level=logging.INFO) as logs:
            await database.init_db()
        return logs.records

    async def test_older_schema_version_is_backed_up(self) -> None:
        _load_dump(self.db_path)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE metadata SET db_schema_version = 2")
        conn.close()

        logs = await self._init_db_logs()

        backup = self.assertBackedUpAndRecreated("legacy", logs, logging.WARNING)
        self.assertEqual(len(_read_rows(backup)["benchmark_suites"]), 1)

    async def test_missing_schema_version_is_backed_up(self) -> None:
        _load_dump(self.db_path)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM metadata")
        conn.close()

        logs = await self._init_db_logs()

        self.assertBackedUpAndRecreated("legacy", logs, logging.WARNING)

    async def test_missing_schema_version_column_is_backed_up(self) -> None:
        _load_dump(self.db_path)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "ALTER TABLE metadata RENAME COLUMN db_schema_version TO version"
            )
        conn.close()

        logs = await self._init_db_logs()

        self.assertBackedUpAndRecreated("legacy", logs, logging.WARNING)

    async def test_sqlite_side_files_move_with_the_backup(self) -> None:
        _load_dump(self.db_path)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE metadata SET db_schema_version = 2")
        conn.close()
        # An empty journal is not "hot", so SQLite leaves it alone.
        (self.tmpdir / "app.db-journal").write_bytes(b"")

        logs = await self._init_db_logs()

        backup = self.assertBackedUpAndRecreated("legacy", logs, logging.WARNING)
        self.assertTrue(backup.with_name(backup.name + "-journal").exists())
        warnings = [r.getMessage() for r in logs if r.levelno == logging.WARNING]
        self.assertTrue(
            any(f"{backup.name}-journal to app.db-journal" in m for m in warnings),
            warnings,
        )

    async def test_schema_that_differs_from_2026_3_is_backed_up(self) -> None:
        _load_dump(self.db_path)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("ALTER TABLE benchmark_suites ADD COLUMN extra TEXT")
        conn.close()

        logs = await self._init_db_logs()

        self.assertBackedUpAndRecreated("legacy", logs, logging.WARNING)

    async def test_failed_migration_is_backed_up(self) -> None:
        _upgrade(self._sync_engine(), "2026_3_baseline")
        real_upgrade = command.upgrade
        calls = 0

        def fail_first_upgrade(config: Config, revision: str, **kw: Any) -> None:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("simulated migration failure")
            real_upgrade(config, revision, **kw)

        with mock.patch.object(command, "upgrade", fail_first_upgrade):
            logs = await self._init_db_logs()

        self.assertBackedUpAndRecreated("failed", logs, logging.ERROR)
        copies = self._files("app.db.pre-*")
        self.assertEqual(len(copies), 1, copies)
        self.assertEqual(self._revision(copies[0]), "2026_3_baseline")


class TestInitDbUnknownRevision(_InitDbTestCase):
    """Databases at revisions this code cannot place stop startup untouched."""

    async def _database_at_head_with_a_suite(self) -> None:
        await database.init_db()
        assert database.async_session_maker is not None
        async with database.async_session_maker() as session:
            session.add(_suite("kept"))
            await session.commit()
        await database.close_db()

    def _alembic_versions(self) -> list[str]:
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute("SELECT version_num FROM alembic_version").fetchall()
        conn.close()
        return sorted(r[0] for r in rows)

    async def assertStartupStopsUnchanged(self, fix: str) -> None:
        before = (self._alembic_versions(), _read_rows(self.db_path))

        with (
            self.assertLogs(level=logging.INFO) as logs,
            self.assertRaises(RuntimeError) as ctx,
        ):
            await database.init_db()

        self.assertEqual((self._alembic_versions(), _read_rows(self.db_path)), before)
        self.assertEqual(self._files("app.db.*"), [], "no backups or copies")
        errors = [r.getMessage() for r in logs.records if r.levelno == logging.ERROR]
        self.assertEqual(errors, [str(ctx.exception)])
        message = errors[0]
        self.assertIn(str(self.db_path), message)
        self.assertIn("The database was not changed", message)
        self.assertIn(fix, message)
        self.assertIn("to start with an empty database", message)
        self.assertIn("app.db-wal", message)

    async def test_database_from_newer_version_stops_startup(self) -> None:
        await self._database_at_head_with_a_suite()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE alembic_version SET version_num = 'f00dcafe0000'")
        conn.close()

        await self.assertStartupStopsUnchanged("Run that newer version again")

    async def test_database_at_several_revisions_stops_startup(self) -> None:
        await self._database_at_head_with_a_suite()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("INSERT INTO alembic_version VALUES ('2026_3_baseline')")
        conn.close()

        await self.assertStartupStopsUnchanged(
            "Run the ViPPET build that created it again"
        )


if __name__ == "__main__":
    unittest.main()
