# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Alembic migration environment for the ViPPET database.

Two ways in:

* From the application (``database.init_db()``): the caller passes an open
  SQLAlchemy connection in ``config.attributes["connection"]``. Migrations
  run on that connection, so an in-memory database keeps its schema and the
  application's logging setup is left alone.
* From the ``alembic`` command line (``make db-migration``): no connection is
  passed, so this module opens its own from ``DATABASE_URL``.

``logging.config.fileConfig`` is never called: it would replace the
application's handlers. Alembic's loggers propagate to the root logger.
"""

import asyncio
import logging

from alembic import context
from alembic.operations import ops
from alembic.runtime.migration import MigrationContext
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

import database
import orm_models  # noqa: F401  # registers ORM tables on Base.metadata

logger = logging.getLogger("alembic.env")

config = context.config
target_metadata = database.Base.metadata

# Same format as the application's handler in api/main.py.
_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"
_LOG_DATEFMT = "%Y-%m-%dT%H:%M:%SZ"


def _skip_empty_autogenerate(
    migration_context: MigrationContext,
    revision: object,
    directives: list[ops.MigrationScript],
) -> None:
    """Do not write a migration file when autogenerate finds no changes."""
    cmd_opts = config.cmd_opts
    if cmd_opts is None or not getattr(cmd_opts, "autogenerate", False):
        return
    upgrade_ops = directives[0].upgrade_ops
    if upgrade_ops is not None and upgrade_ops.is_empty():
        directives[:] = []
        logger.info("No schema changes detected; no migration created.")


def _run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        # SQLite cannot ALTER most things in place; batch mode recreates the
        # table instead.
        render_as_batch=True,
        compare_type=True,
        process_revision_directives=_skip_empty_autogenerate,
    )
    with context.begin_transaction():
        context.run_migrations()


async def _run_with_own_connection() -> None:
    engine = create_async_engine(database.DATABASE_URL, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run_migrations)
    finally:
        await engine.dispose()


def _configure_command_line_logging() -> None:
    if not logging.getLogger().handlers:
        logging.basicConfig(
            level=logging.INFO, format=_LOG_FORMAT, datefmt=_LOG_DATEFMT
        )


if context.is_offline_mode():
    _configure_command_line_logging()
    context.configure(
        url=database.DATABASE_URL,
        target_metadata=target_metadata,
        render_as_batch=True,
        literal_binds=True,
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    shared_connection = config.attributes.get("connection")
    if shared_connection is None:
        _configure_command_line_logging()
        asyncio.run(_run_with_own_connection())
    else:
        _run_migrations(shared_connection)
