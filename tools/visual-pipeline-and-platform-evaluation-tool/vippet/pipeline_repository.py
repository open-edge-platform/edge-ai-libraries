# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""
Database access for pipelines and their variants.

Functions flush but never commit: the caller owns the transaction. They return
every stored variant; hiding variants the platform cannot run is up to the caller.
"""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from internal_types import InternalPipeline, InternalVariant
from orm_models import PipelineRow, PipelineVariantRow
from pipeline_codec import pipeline_to_row, row_to_pipeline, variant_to_row


async def list_pipelines(session: AsyncSession) -> list[InternalPipeline]:
    """Return all pipelines in insertion order."""
    rows = await session.scalars(select(PipelineRow).order_by(PipelineRow.pk))
    return [row_to_pipeline(row) for row in rows]


async def get_pipeline(
    session: AsyncSession, pipeline_id: str
) -> InternalPipeline | None:
    """Return the pipeline with the given id, or None."""
    row = await _get_row(session, pipeline_id)
    return row_to_pipeline(row) if row is not None else None


async def list_pipeline_ids(session: AsyncSession) -> list[str]:
    """Return the ids of all pipelines in insertion order."""
    ids = await session.scalars(select(PipelineRow.id).order_by(PipelineRow.pk))
    return list(ids)


async def insert_pipeline(session: AsyncSession, pipeline: InternalPipeline) -> None:
    """Insert a pipeline with its variants."""
    session.add(pipeline_to_row(pipeline))
    await session.flush()


async def update_pipeline_fields(
    session: AsyncSession,
    pipeline_id: str,
    *,
    name: str | None,
    description: str | None,
    tags: list[str] | None,
    modified_at: datetime,
) -> InternalPipeline | None:
    """
    Set the given fields of a pipeline; a None field keeps its stored value.

    Returns:
        InternalPipeline | None: The updated pipeline, or None if it does not exist.
    """
    row = await _get_row(session, pipeline_id)
    if row is None:
        return None
    if name is not None:
        row.name = name
    if description is not None:
        row.description = description
    if tags is not None:
        row.tags = list(tags)
    row.modified_at = modified_at
    await session.flush()
    return row_to_pipeline(row)


async def delete_pipeline(session: AsyncSession, pipeline_id: str) -> bool:
    """Delete a pipeline with its variants; return False if it does not exist."""
    row = await _get_row(session, pipeline_id)
    if row is None:
        return False
    await session.delete(row)
    await session.flush()
    return True


async def insert_variant(
    session: AsyncSession, pipeline_id: str, variant: InternalVariant
) -> None:
    """
    Append a variant to a pipeline.

    Raises:
        ValueError: If the pipeline does not exist.
    """
    row = await _require_row(session, pipeline_id)
    row.variants.append(variant_to_row(variant))
    await session.flush()


async def update_variant(
    session: AsyncSession, pipeline_id: str, variant: InternalVariant
) -> None:
    """
    Store every field of a variant, matched by its id within the pipeline.

    Raises:
        ValueError: If the pipeline or the variant does not exist.
    """
    variant_row = _find_variant_row(
        await _require_row(session, pipeline_id), variant.id
    )
    if variant_row is None:
        raise ValueError(
            f"Variant '{variant.id}' not found in pipeline '{pipeline_id}'."
        )
    variant_row.name = variant.name
    variant_row.read_only = variant.read_only
    variant_row.pipeline_graph = variant.pipeline_graph.to_dict()
    variant_row.pipeline_graph_simple = variant.pipeline_graph_simple.to_dict()
    variant_row.created_at = variant.created_at
    variant_row.modified_at = variant.modified_at
    await session.flush()


async def delete_variant(
    session: AsyncSession, pipeline_id: str, variant_id: str
) -> bool:
    """Delete a variant; return False if the pipeline or the variant does not exist."""
    row = await _get_row(session, pipeline_id)
    variant_row = _find_variant_row(row, variant_id) if row is not None else None
    if row is None or variant_row is None:
        return False
    row.variants.remove(variant_row)
    await session.flush()
    return True


async def _get_row(session: AsyncSession, pipeline_id: str) -> PipelineRow | None:
    return await session.scalar(
        select(PipelineRow).where(PipelineRow.id == pipeline_id)
    )


async def _require_row(session: AsyncSession, pipeline_id: str) -> PipelineRow:
    row = await _get_row(session, pipeline_id)
    if row is None:
        raise ValueError(f"Pipeline with id '{pipeline_id}' not found.")
    return row


def _find_variant_row(row: PipelineRow, variant_id: str) -> PipelineVariantRow | None:
    return next((v for v in row.variants if v.id == variant_id), None)
