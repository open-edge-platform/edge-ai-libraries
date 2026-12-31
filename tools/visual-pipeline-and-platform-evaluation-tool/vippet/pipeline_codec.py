# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Conversion between ``InternalPipeline`` and its database rows."""

from datetime import datetime, timezone

from graph import Graph
from internal_types import (
    InternalPipeline,
    InternalPipelineSource,
    InternalPipelineType,
    InternalVariant,
)
from orm_models import PipelineRow, PipelineVariantRow


def pipeline_to_row(pipeline: InternalPipeline) -> PipelineRow:
    """Build a new pipeline row, with its variant rows, from a pipeline."""
    return PipelineRow(
        id=pipeline.id,
        name=pipeline.name,
        description=pipeline.description,
        source=pipeline.source.value,
        type=pipeline.type.value,
        tags=list(pipeline.tags),
        thumbnail=pipeline.thumbnail,
        created_at=pipeline.created_at,
        modified_at=pipeline.modified_at,
        variants=[variant_to_row(variant) for variant in pipeline.variants],
    )


def row_to_pipeline(row: PipelineRow) -> InternalPipeline:
    """Build a pipeline from a row whose variants are loaded."""
    return InternalPipeline(
        id=row.id,
        name=row.name,
        description=row.description,
        source=InternalPipelineSource(row.source),
        type=InternalPipelineType(row.type),
        tags=list(row.tags),
        variants=[_row_to_variant(variant) for variant in row.variants],
        thumbnail=row.thumbnail,
        created_at=_as_utc(row.created_at),
        modified_at=_as_utc(row.modified_at),
    )


def variant_to_row(variant: InternalVariant) -> PipelineVariantRow:
    """Build a new variant row, not yet attached to a pipeline row."""
    return PipelineVariantRow(
        id=variant.id,
        name=variant.name,
        read_only=variant.read_only,
        pipeline_graph=variant.pipeline_graph.to_dict(),
        pipeline_graph_simple=variant.pipeline_graph_simple.to_dict(),
        created_at=variant.created_at,
        modified_at=variant.modified_at,
    )


def _row_to_variant(row: PipelineVariantRow) -> InternalVariant:
    return InternalVariant(
        id=row.id,
        name=row.name,
        read_only=row.read_only,
        pipeline_graph=Graph.from_dict(row.pipeline_graph),
        pipeline_graph_simple=Graph.from_dict(row.pipeline_graph_simple),
        created_at=_as_utc(row.created_at),
        modified_at=_as_utc(row.modified_at),
    )


def _as_utc(value: datetime) -> datetime:
    # SQLite drops the timezone; every stored timestamp is UTC.
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
