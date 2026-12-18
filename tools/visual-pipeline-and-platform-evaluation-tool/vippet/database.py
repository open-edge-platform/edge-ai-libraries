# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""
Database configuration and initialization for ViPPET backend.

Handles SQLAlchemy async engine setup, session factory, and database lifecycle.
The schema is managed by Alembic migrations (see db_migrations.py and
migrations/), applied by init_db() at startup.
"""

import logging
import os
from pathlib import Path
from typing import Any, AsyncGenerator
from sqlalchemy.engine import URL, make_url

from sqlalchemy import MetaData
from sqlalchemy.ext.asyncio import (
    create_async_engine,
    AsyncSession,
    async_sessionmaker,
)
from sqlalchemy.orm import declarative_base
from sqlalchemy.pool import NullPool, StaticPool

from db_migrations import migrate_to_head

logger = logging.getLogger(__name__)

# Constraint names generated for every table. Stable names let Alembic batch
# migrations on SQLite find and change constraints. Migrations keep their own
# copy of this dict, so changing it here needs a migration that renames
# existing constraints.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

# Base class for all ORM models
Base = declarative_base(metadata=MetaData(naming_convention=NAMING_CONVENTION))

# Database URL from environment. The default is the container path that
# compose mounts from shared/db. Unit tests use their own temporary file or
# "sqlite+aiosqlite:///:memory:".
DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite+aiosqlite:////db/app.db")

# SQLAlchemy async engine configuration
engine = None
async_session_maker = None


def _load_orm_models() -> None:
    """
    Import ORM model modules so they register with Base metadata.

    Add SQLAlchemy ORM classes in orm_models.py (or modules imported from it).
    """
    import orm_models  # noqa: F401


def _database_file(url: URL) -> Path | None:
    """Return the file of a file-based SQLite database, else None."""
    if url.get_backend_name() != "sqlite":
        return None
    if not url.database or url.database == ":memory:":
        return None
    return Path(url.database).expanduser()


def _is_in_memory_sqlite(url: URL) -> bool:
    return url.get_backend_name() == "sqlite" and _database_file(url) is None


def _ensure_sqlite_database_path() -> None:
    """
    Ensure the parent directory exists for file-based SQLite databases.

    Raises:
        PermissionError: If the database directory exists but is not writable.
    """
    db_file = _database_file(make_url(DATABASE_URL))
    if db_file is None:
        return

    db_dir = db_file.parent
    db_dir.mkdir(parents=True, exist_ok=True)

    if not os.access(db_dir, os.W_OK):
        raise PermissionError(
            f"SQLite directory is not writable: '{db_dir}'. "
            "Check docker volume permissions for shared/db."
        )


def _get_engine_kwargs() -> dict[str, Any]:
    """
    Get engine kwargs based on database type.

    Returns:
        dict: Engine configuration including pooling, echo, and type-specific options
    """
    engine_kwargs: dict[str, Any] = {
        "echo": os.environ.get("DB_ECHO", "false").lower() == "true",
        "future": True,
    }

    url = make_url(DATABASE_URL)
    if _is_in_memory_sqlite(url):
        # Each connection to ":memory:" gets its own empty database, so every
        # session must share the one connection that holds the schema.
        engine_kwargs["poolclass"] = StaticPool
    elif url.get_backend_name() == "sqlite":
        # Use NullPool for SQLite files (avoids locking issues)
        engine_kwargs["poolclass"] = NullPool
    else:
        # For production databases (PostgreSQL, MySQL, etc.)
        engine_kwargs.update(
            {
                "pool_size": int(os.environ.get("DB_POOL_SIZE", 10)),
                "max_overflow": int(os.environ.get("DB_MAX_OVERFLOW", 20)),
                "pool_pre_ping": True,  # Verify connections before using
                "pool_recycle": 3600,  # Recycle connections every hour
            }
        )

    return engine_kwargs


async def init_db() -> None:
    """
    Initialize database engine and session factory.

    Brings the schema to the latest Alembic revision first: see
    db_migrations.migrate_to_head() for how existing databases are upgraded,
    adopted, backed up and recreated, or refused.

    Call this during FastAPI startup to set up the database connection.
    """
    global engine, async_session_maker

    url = make_url(DATABASE_URL)
    logger.info("Initializing database: %s", url.render_as_string(hide_password=True))

    # For file-based SQLite, ensure the DB directory exists before connecting.
    _ensure_sqlite_database_path()

    # Ensure ORM models are imported so migrations can compare against them.
    _load_orm_models()

    # Create async engine
    engine = create_async_engine(
        DATABASE_URL,
        **_get_engine_kwargs(),
    )

    await migrate_to_head(engine, _database_file(url))

    # Create async session factory
    async_session_maker = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )

    # Seed startup data in an idempotent way.
    if os.environ.get("DB_SEED_ON_STARTUP", "true").lower() == "true":
        from db_seed import seed_initial_data

        await seed_initial_data(async_session_maker)

    logger.info("Database initialization complete")


async def close_db() -> None:
    """
    Close database connections.

    Call this during FastAPI shutdown to clean up database resources.
    """
    global engine

    if engine:
        await engine.dispose()
        logger.info("Database connections closed")


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """
    Dependency for FastAPI routes to get a database session.

    Usage:
        @app.get("/items")
        async def get_items(session: AsyncSession = Depends(get_session)):
            result = await session.execute(select(Item))
            return result.scalars().all()

    Yields:
        AsyncSession: SQLAlchemy async session

    Raises:
        RuntimeError: If database has not been initialized
    """
    if not async_session_maker:
        raise RuntimeError("Database not initialized. Call init_db() first.")

    async with async_session_maker() as session:
        try:
            yield session
        except Exception as e:
            await session.rollback()
            logger.error(f"Database session error: {e}")
            raise
        finally:
            await session.close()
