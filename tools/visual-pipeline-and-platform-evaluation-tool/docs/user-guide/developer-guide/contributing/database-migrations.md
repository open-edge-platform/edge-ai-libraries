<!-- SPDX-FileCopyrightText: (C) 2026 Intel Corporation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Database migrations

The ViPPET backend stores benchmark suites and their runs, the model catalog
and custom models in a SQLite database (`shared/db/app.db` on the host,
`/db/app.db` in the `vippet` container). Its schema is managed by
[Alembic](https://alembic.sqlalchemy.org/) migrations, which the backend
applies by itself at startup.

**Every change to `vippet/orm_models.py` needs a migration.** `make test`
fails when the ORM models and the migrations disagree.

## Layout

```text
vippet/
├── orm_models.py          # SQLAlchemy ORM models (the target schema)
├── database.py            # Engine, sessions, naming convention, init_db()
├── db_migrations.py       # Startup logic: upgrade, adopt, back up and recreate, or refuse
├── db_seed.py             # Insert-only seeding from YAML, runs after migrations
├── alembic.ini            # Alembic configuration
└── migrations/
    ├── env.py             # Migration environment (see below)
    ├── script.py.mako     # Template for new migration files
    └── versions/          # One file per migration
```

`migrations/env.py` has two ways in:

- **From the application.** `init_db()` passes its own open connection in
  `config.attributes["connection"]`, and migrations run on it. An in-memory
  database therefore keeps its schema.
- **From the `alembic` command line**, for example in `make db-migration`.
  `env.py` opens its own connection from `DATABASE_URL`.

`env.py` never calls `logging.config.fileConfig`, and `alembic.ini` has no
logging sections. Inside the application, Alembic's log lines
(`alembic.runtime.migration`, for example
`Running upgrade 2026_3_baseline -> 28bda4b8794d`) go through the
application's handler, in the same format, and follow `APP_LOG_LEVEL`. On the
command line `env.py` sets up the same format at `INFO`.

Migrations run in batch mode (`render_as_batch=True`): SQLite cannot
`ALTER` most things in place, so Alembic copies the table into a new one.
Column types are compared too (`compare_type=True`).

## What happens at startup

`init_db()` (called from the FastAPI lifespan in `vippet/api/main.py`)
inspects the database before anything else uses it:

| Database state                                                                                          | Action                                                                        |
| ------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| No tables (fresh database)                                                                              | Create the schema: upgrade to head.                                           |
| At the head revision                                                                                    | Nothing.                                                                      |
| At an older revision known to the code                                                                  | Copy the file (see below), upgrade to head; the copy is kept.                 |
| No `alembic_version` table, `metadata.db_schema_version` is 3, and the schema matches `2026_3_baseline` | Copy the file, record it as `2026_3_baseline`, upgrade; the copy is kept.     |
| No `alembic_version` table and anything else (older ViPPET, schema edited by hand)                      | Back up and recreate, reason `legacy`, logged at WARNING.                     |
| At a revision unknown to the code (created by a newer ViPPET)                                           | Refuse to start, logged at ERROR. The file is not changed.                    |
| At several revisions at once (created by a development build)                                           | Refuse to start, logged at ERROR. The file is not changed.                    |
| The upgrade raises                                                                                      | Back up and recreate, reason `failed`, logged at ERROR with the traceback.    |

**Back up and recreate** atomically renames `app.db` (and any `-journal`,
`-wal`, `-shm` files next to it) to `app.db.bak-<UTC timestamp>-<reason>`,
then creates a new database at head. The log line gives the backup path and
how to restore it. In-memory databases are never backed up.

**Refuse to start** logs one ERROR line and raises `RuntimeError`, so the
backend exits with `Application startup failed` and `make run` reports that
`vippet` failed to start. The database is valid, just not for this version,
so it is left as it is. See
[Database from a newer or development build](#database-from-a-newer-or-development-build).

**Pre-migration copy:** before upgrading a database that holds data, ViPPET
copies it to `app.db.pre-<head>-<UTC timestamp>`. The copy is kept after the
upgrade. Restoring it on the same ViPPET version only runs the same
migration again, so it is useful with the previous ViPPET version, or with
a later release that fixes a broken migration. If the upgrade fails, the
ERROR log names it as the file to restore, because the `failed` backup may
be half-migrated.

**Cleaning up:** ViPPET never deletes `app.db.pre-*` copies or
`app.db.bak-*` backups. Once you have checked that the migrated database
holds your data, delete them by hand from the database folder, together
with any `-journal`, `-wal` and `-shm` files that share their name.

Seeding (`db_seed.py`) runs after the migrations.

### Restoring a backup

The log line of a backup gives these steps with the actual file names. The
database folder is `shared/db` on the host (`/db` in the container).

1. Stop ViPPET: `make stop`.
1. Move the current database aside: `app.db` and any `app.db-journal`,
   `app.db-wal` and `app.db-shm` files next to it. Moving rather than
   deleting keeps whatever was written to the new database.
1. Copy the backup to `app.db`, together with its sidecar files under the
   matching names. A sidecar can hold data the database needs, so copy it
   whenever it exists. For example:

   ```bash
   cd shared/db
   mkdir -p replaced
   mv app.db replaced/
   # Also move app.db-journal, app.db-wal and app.db-shm, if they exist.
   cp app.db.bak-20270115T101500Z-legacy app.db
   # Only if it exists:
   cp app.db.bak-20270115T101500Z-legacy-journal app.db-journal
   ```

1. Start a ViPPET version that supports it: `make run`. For a `failed`
   migration, restore the `app.db.pre-*` copy named in the log instead: it
   is the database as it was before the migration.

### Database from a newer or development build

If you go back to an older ViPPET image (2027.0 or later) after a newer one
has migrated the database, the older version does not know the database's
revision. The backend stops with an ERROR like this in `docker logs vippet`:

```text
Database /db/app.db is at revision 1a2b3c4d5e6f, which this ViPPET version does not know; a newer ViPPET version created it. The database was not changed. Run that newer version again, or, to start with an empty database, ...
```

Either:

- run the newer version again (`make build run` on its branch, or its
  image), which opens the database as it is; or
- start the older version with an empty database: stop ViPPET and move
  `app.db` and any `app.db-journal`, `app.db-wal` and `app.db-shm` files out
  of `shared/db`. Keep them, so you can put them back when you upgrade
  again.

A database at several revisions at once comes from a development build
with branched migration history. It stops startup the same way; run that
build again or start with an empty database.

ViPPET 2026.3 predates this check: it opens a migrated database without
looking at its revision. To go back to 2026.3, restore the `app.db.pre-*`
copy made when the newer version first migrated the database, as described
in [Restoring a backup](#restoring-a-backup). It does not hold anything
written since that upgrade.

## Changing the schema

1. Edit `vippet/orm_models.py`.
1. Generate the migration from the repository root:

   ```bash
   make db-migration NAME="add notes to benchmark suites"
   ```

   This runs in the local venv (`.venv`, created on first use). It upgrades
   a throwaway SQLite database to the current head, runs
   `alembic revision --autogenerate` against it, and writes
   `vippet/migrations/versions/<date>_<revision>_<name>.py`. The new file is
   formatted and lint-fixed with `ruff`. If the models match the
   migrations, no file is created and the log says
   `No schema changes detected`. `NAME` is required and must be given on
   the `make` command line.

1. Review the generated file. Autogenerate is a draft:
   - Renamed columns or tables show up as a drop plus an add, which loses
     data. Replace them with `batch_op.alter_column(..., new_column_name=...)`
     or `op.rename_table(...)`.
   - A new `NOT NULL` column on a table that has rows needs a
     `server_default`, or a nullable column, a backfill and then
     `nullable=False`.
   - Constraints get names from the naming convention in `database.py`
     (`pk_<table>`, `fk_<table>_<column>_<referred table>`,
     `uq_<table>_<column>`, `ix_<column label>`). Refer to them by these
     names when you drop or change them.
   - Write a `downgrade()`. Users cannot downgrade (from 2027.0 on, an
     older image refuses to start on a database a newer one migrated), but
     the unit tests run every migration down and up again.
   - Keep the migration self-contained: do not import application code
     such as `orm_models` or `database`. Later changes to that code would
     change what an old migration does.
1. Run `make lint test` and commit the migration together with the model
   change.

### Data-only migrations

Changes to rows that already exist go into a migration's `upgrade()`, never
into `db_seed.py`. Examples: filling a new column for existing rows,
renaming a stored status value. `db_seed.py` stays idempotent and
insert-only. Create an empty migration and write it by hand:

```bash
make db-migration NAME="rename status passed to completed" EMPTY=1
```

Use `op.execute()` with SQLAlchemy Core statements (`sa.table()`,
`sa.update()`) rather than raw SQL strings, so migrations stay
dialect-neutral.

### When two branches both add a migration

The history must have a single head. If your branch and `main` each added a
migration on top of the same revision, `make test` fails with
`Migration history has several heads`. Set `down_revision` in your migration
to the head on `main` (rebase), and check that the generated operations still
make sense on top of it.

## Tests

`vippet/tests/unit/db_migrations_test.py` runs in `make test`, which CI
requires to pass:

- **Merge guard.** An empty database upgraded to head must match the ORM
  models (`alembic.autogenerate.compare_metadata`). The history must have
  one head. Every migration must go down to base and back up.
- **Startup behaviour through `init_db()`.** Each row of the table above
  has a test, plus in-memory databases and logging.
- **Upgrades from released versions.**
  - `tests/unit/fixtures/db/release-2026.3.sql` is a database created by
    the `release-2026.3.0` code, before Alembic existed. The test checks
    that it is adopted with all its rows.
  - `RELEASE_REVISIONS` lists the head revision of each later release. For
    each one, the test builds a database at that revision, inserts sample
    rows, and checks they survive the upgrade to head.

### Release checklist

When a release branch is cut, add its head revision to `RELEASE_REVISIONS`
in `vippet/tests/unit/db_migrations_test.py` on `main`:

```bash
cd vippet && ../.venv/bin/alembic heads
```

```python
RELEASE_REVISIONS = {
    "2026.3": "2026_3_baseline",
    "2027.0": "<head revision of release-2027.0>",
}
```

No SQL dump is needed for these releases: their databases have an Alembic
revision, so the test builds them by upgrading to that revision.

### How the 2026.3 fixture was made

The dump was generated once, from a `git worktree` of `release-2026.3.0`:

1. `init_db()` of that release ran with `DB_SEED_ON_STARTUP=false` against
   a temporary file.
1. Hand-written rows were inserted into every table: a benchmark suite
   with a workload and test case, a suite, workload and test case run with
   metrics, one catalog model and one custom model with variants.
1. The database was dumped with Python's `sqlite3` `iterdump()`, and an
   SPDX header was added.

Do not regenerate or edit it. It stands for databases that users already
have.

## Related pages

- [Backend contributing guide](./backend.md)
- [ViPPET Backend architecture](../architecture/vippet-be.md)
