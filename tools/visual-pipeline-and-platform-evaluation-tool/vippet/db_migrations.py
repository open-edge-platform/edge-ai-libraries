# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Bring the ViPPET database schema to the latest Alembic revision at startup.

Called by ``database.init_db()``. Migrations run in-process on the
application's engine, through the Alembic environment in ``migrations/``.
See docs/user-guide/developer-guide/contributing/database-migrations.md.
"""

import logging
import os
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import cache
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

logger = logging.getLogger(__name__)

_ALEMBIC_INI = Path(__file__).resolve().parent / "alembic.ini"

# Databases created by release 2026.3 have no Alembic version table. They are
# recognized by this schema version (in the "metadata" table) and by having
# exactly the schema of this revision.
BASELINE_REVISION = "2026_3_baseline"
_BASELINE_SCHEMA_VERSION = 3

# SQLite files that belong to a database and must move or be copied with it.
_SQLITE_SIDECARS = ("-journal", "-wal", "-shm")

_LEGACY_REASON = (
    "it was created by a ViPPET version older than 2026.3 or its schema was"
    " changed by hand"
)


def alembic_config(connection: Connection | None = None) -> Config:
    """Alembic config for the ViPPET migrations, optionally on a connection."""
    config = Config(str(_ALEMBIC_INI))
    if connection is not None:
        config.attributes["connection"] = connection
    return config


def _head_revision() -> str:
    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    if head is None:
        raise RuntimeError("No Alembic migrations found in migrations/versions")
    return head


def _schema_signature(connection: Connection) -> dict[str, Any]:
    """Tables, columns, keys and indexes, ignoring constraint names.

    Release 2026.3 created unnamed constraints while the baseline migration
    names them, so names must not count when recognizing a 2026.3 database.
    """
    insp = inspect(connection)
    signature: dict[str, Any] = {}
    for table in insp.get_table_names():
        if table == "alembic_version":
            continue
        signature[table] = (
            [
                (c["name"], str(c["type"]), c["nullable"], c.get("default"))
                for c in insp.get_columns(table)
            ],
            insp.get_pk_constraint(table)["constrained_columns"],
            sorted(
                (
                    tuple(fk["constrained_columns"]),
                    fk["referred_table"],
                    tuple(fk["referred_columns"]),
                    (fk.get("options") or {}).get("ondelete"),
                )
                for fk in insp.get_foreign_keys(table)
            ),
            sorted(
                tuple(uq["column_names"]) for uq in insp.get_unique_constraints(table)
            ),
            sorted(
                (ix["name"], tuple(ix["column_names"]), bool(ix["unique"]))
                for ix in insp.get_indexes(table)
            ),
        )
    return signature


@contextmanager
def _quiet_alembic() -> Iterator[None]:
    """Hide Alembic's INFO lines for internal work users need not see."""
    alembic_logger = logging.getLogger("alembic")
    level = alembic_logger.level
    alembic_logger.setLevel(logging.WARNING)
    try:
        yield
    finally:
        alembic_logger.setLevel(level)


@cache
def _baseline_signature() -> dict[str, Any]:
    """Schema signature of an empty database migrated to the baseline."""
    scratch = create_engine("sqlite://")
    try:
        with scratch.begin() as connection, _quiet_alembic():
            command.upgrade(alembic_config(connection), BASELINE_REVISION)
            return _schema_signature(connection)
    finally:
        scratch.dispose()


def _is_release_2026_3_database(connection: Connection) -> bool:
    """True for a database created by release 2026.3, before Alembic."""
    insp = inspect(connection)
    if "metadata" not in insp.get_table_names():
        return False
    # Check the column first: querying a missing one would abort startup
    # instead of backing the database up as legacy.
    if "db_schema_version" not in {c["name"] for c in insp.get_columns("metadata")}:
        return False
    versions = connection.execute(text("SELECT db_schema_version FROM metadata"))
    if [tuple(row) for row in versions] != [(_BASELINE_SCHEMA_VERSION,)]:
        return False
    return _schema_signature(connection) == _baseline_signature()


def _upgrade_to_head(connection: Connection, *, stamp_baseline: bool = False) -> None:
    config = alembic_config(connection)
    if stamp_baseline:
        command.stamp(config, BASELINE_REVISION)
    command.upgrade(config, "head")


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _unused_path(path: Path) -> Path:
    candidate, n = path, 1
    while candidate.exists():
        candidate = path.with_name(f"{path.name}.{n}")
        n += 1
    return candidate


def _with_suffix(path: Path, suffix: str) -> Path:
    return path.with_name(path.name + suffix)


def _sidecars(db_file: Path) -> list[str]:
    """Suffixes of the SQLite sidecar files that exist next to ``db_file``."""
    return [s for s in _SQLITE_SIDECARS if _with_suffix(db_file, s).exists()]


def _copy_before_migration(db_file: Path, target: str) -> Path:
    copy = _unused_path(
        db_file.with_name(f"{db_file.name}.pre-{target}-{_timestamp()}")
    )
    shutil.copy2(db_file, copy)
    for suffix in _sidecars(db_file):
        shutil.copy2(_with_suffix(db_file, suffix), _with_suffix(copy, suffix))
    return copy


def _move_aside(db_file: Path, reason: str) -> Path:
    """Atomically rename the database (and its SQLite sidecars) to a backup."""
    backup = _unused_path(
        db_file.with_name(f"{db_file.name}.bak-{_timestamp()}-{reason}")
    )
    sidecars = _sidecars(db_file)
    os.replace(db_file, backup)
    for suffix in sidecars:
        os.replace(_with_suffix(db_file, suffix), _with_suffix(backup, suffix))
    return backup


def _database_files(db_file: Path) -> str:
    """``db_file`` and its SQLite sidecars, as a phrase for log messages."""
    *others, last = [db_file.name + s for s in _SQLITE_SIDECARS]
    return f"{db_file.name} and any {', '.join(others)} and {last} files"


def _restore_hint(backup: Path, db_file: Path) -> str:
    """Steps to put ``backup`` (and its sidecars) back in place of ``db_file``.

    Uses file names only: the log comes from inside the container, where the
    database folder has a different path than on the host.
    """
    renames = [f"{backup.name} to {db_file.name}"] + [
        f"{backup.name}{s} to {db_file.name}{s}" for s in _sidecars(backup)
    ]
    return (
        "To restore it: stop ViPPET; in the database folder (shared/db on the"
        f" host with the default compose setup), move {_database_files(db_file)}"
        f" aside; rename {' and '.join(renames)}; start a ViPPET version that"
        " supports it. See"
        " docs/user-guide/developer-guide/contributing/database-migrations.md,"
        ' "Restoring a backup".'
    )


@dataclass(frozen=True)
class _Refusal:
    """Why startup stops for a database this code cannot upgrade from."""

    # Completes "Database <path> ...", e.g. "is at revision X, which ...".
    problem: str
    # First way forward, e.g. "Run that newer version again".
    fix: str


def _refusal_message(db_file: Path | None, refusal: _Refusal) -> str:
    """The ERROR line, and RuntimeError text, for a refused database."""
    where = db_file if db_file is not None else "(in memory)"
    message = (
        f"Database {where} {refusal.problem}. The database was not changed."
        f" {refusal.fix}"
    )
    if db_file is None:
        return message + "."
    return (
        f"{message}, or, to start with an empty database, stop ViPPET and move"
        f" {_database_files(db_file)} out of the database folder (shared/db on"
        " the host with the default compose setup). See"
        " docs/user-guide/developer-guide/contributing/database-migrations.md,"
        ' "Database from a newer or development build".'
    )


@dataclass(frozen=True)
class _DbState:
    """What startup found in the database."""

    # Alembic revision the database is at, if this code knows it.
    current: str | None = None
    # A release 2026.3 database to record as BASELINE_REVISION.
    adopt: bool = False
    # No Alembic version and not a release 2026.3 database: back it up and
    # create a new one.
    legacy: bool = False
    # A valid database this code cannot upgrade from (created by a newer or a
    # development build): startup stops without changing it.
    refusal: _Refusal | None = None


def _read_state(connection: Connection, known: frozenset[str]) -> _DbState:
    found = MigrationContext.configure(connection).get_current_heads()
    if found:
        unknown = [rev for rev in found if rev not in known]
        if unknown:
            return _DbState(
                refusal=_Refusal(
                    problem=f"is at revision {', '.join(unknown)}, which this"
                    " ViPPET version does not know; a newer ViPPET version"
                    " created it",
                    fix="Run that newer version again",
                )
            )
        if len(found) == 1:
            return _DbState(current=found[0])
        return _DbState(
            refusal=_Refusal(
                problem=f"is at several revisions at once ({', '.join(found)});"
                " a development build probably created it",
                fix="Run the ViPPET build that created it again",
            )
        )

    tables = set(inspect(connection).get_table_names()) - {"alembic_version"}
    if not tables:
        return _DbState()
    if _is_release_2026_3_database(connection):
        return _DbState(adopt=True)
    return _DbState(legacy=True)


def _known_revisions() -> frozenset[str]:
    script = ScriptDirectory.from_config(alembic_config())
    return frozenset(rev.revision for rev in script.walk_revisions())


async def _upgrade(engine: AsyncEngine, *, stamp_baseline: bool = False) -> None:
    async with engine.begin() as connection:
        await connection.run_sync(_upgrade_to_head, stamp_baseline=stamp_baseline)


async def migrate_to_head(engine: AsyncEngine, db_file: Path | None) -> None:
    """Upgrade the database behind ``engine`` to the head revision.

    * Empty database: create the schema.
    * Known revision: copy the file, then upgrade.
    * Release 2026.3 database (no Alembic version yet): copy the file,
      record it as BASELINE_REVISION, then upgrade.
    * Unknown revision (newer ViPPET) or several revisions at once: stop
      startup and leave the file unchanged.
    * Any other database without an Alembic version (legacy), or a failed
      upgrade: rename the file to a backup and create a new database.
    * Pre-migration copies and backups are never deleted.

    Args:
        engine: The application's engine. For file databases it must not pool
            connections, so the file can be renamed between steps.
        db_file: The SQLite database file, or None when there is no file to
            back up (in-memory database).

    Raises:
        RuntimeError: The database is at a revision this code cannot upgrade
            from, or it cannot be migrated and there is no file to back up.
    """
    head = _head_revision()

    async with engine.connect() as connection:
        state = await connection.run_sync(_read_state, _known_revisions())

    if state.refusal is not None:
        message = _refusal_message(db_file, state.refusal)
        logger.error(message)
        raise RuntimeError(message)

    if state.legacy:
        if db_file is None:
            raise RuntimeError(f"Database cannot be migrated: {_LEGACY_REASON}")
        backup = _move_aside(db_file, "legacy")
        logger.warning(
            "Database %s cannot be migrated: %s. Moved it to %s and created a new"
            " database. %s",
            db_file,
            _LEGACY_REASON,
            backup,
            _restore_hint(backup, db_file),
        )
        state = _DbState()

    if state.current == head:
        logger.info("Database at head revision %s", head)
        return

    if state.adopt:
        logger.info(
            "Database was created by ViPPET 2026.3; recording it as revision %s"
            " and upgrading to %s",
            BASELINE_REVISION,
            head,
        )
    elif state.current is None:
        logger.info("Database is empty; creating schema at revision %s", head)
    else:
        logger.info("Database at revision %s, upgrading to %s", state.current, head)

    has_data = state.adopt or state.current is not None
    copy: Path | None = None
    if db_file is not None and has_data:
        copy = _copy_before_migration(db_file, head)
        logger.info("Copied the database to %s before migrating it", copy)

    try:
        await _upgrade(engine, stamp_baseline=state.adopt)
    except Exception:
        if db_file is None or copy is None:
            raise
        backup = _move_aside(db_file, "failed")
        logger.error(
            "Migrating database %s to revision %s failed. Moved it to %s and"
            " created a new database. A copy from before the migration is at"
            " %s. %s",
            db_file,
            head,
            backup,
            copy,
            _restore_hint(copy, db_file),
            exc_info=True,
        )
        await _upgrade(engine)
    else:
        if copy is not None:
            logger.info(
                "Migration succeeded. The copy from before the migration is kept"
                " at %s; delete it once you have checked your data.",
                copy,
            )

    logger.info("Database at head revision %s", head)
