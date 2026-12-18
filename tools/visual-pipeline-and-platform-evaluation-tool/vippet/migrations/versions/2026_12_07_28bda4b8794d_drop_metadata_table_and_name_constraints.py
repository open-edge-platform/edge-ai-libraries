# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Drop the metadata table and name constraints.

Revision ID: 28bda4b8794d
Revises: 2026_3_baseline
Create Date: 2026-12-07 10:41:45.331624+00:00

* The ``metadata`` table held ``db_schema_version``; Alembic's
  ``alembic_version`` table replaces it.
* Databases created by release 2026.3 have unnamed primary key, foreign key
  and unique constraints. Rebuilding every table with the naming convention
  gives them the same names as databases created by the migrations, so later
  migrations can refer to constraints by name. On databases that already
  have the names, the rebuild changes nothing.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "28bda4b8794d"
down_revision: str | Sequence[str] | None = "2026_3_baseline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Copy of database.NAMING_CONVENTION at the time of this migration. Kept
# here so later changes to the application code do not change this step.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

TABLES = (
    "benchmark_suites",
    "benchmark_workloads",
    "benchmark_test_cases",
    "benchmark_suite_runs",
    "benchmark_workload_runs",
    "benchmark_test_case_runs",
    "models",
    "model_variants",
)


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_table("metadata")
    for table in TABLES:
        with op.batch_alter_table(
            table, recreate="always", naming_convention=NAMING_CONVENTION
        ):
            pass


def downgrade() -> None:
    """Downgrade schema.

    Constraint names are kept: they do not affect the 2026.3 code.
    """
    op.create_table(
        "metadata",
        sa.Column("id", sa.INTEGER(), nullable=False),
        sa.Column("db_schema_version", sa.INTEGER(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_metadata")),
    )
    op.execute(
        sa.table(
            "metadata",
            sa.column("id", sa.Integer()),
            sa.column("db_schema_version", sa.Integer()),
        )
        .insert()
        .values(id=1, db_schema_version=3)
    )
