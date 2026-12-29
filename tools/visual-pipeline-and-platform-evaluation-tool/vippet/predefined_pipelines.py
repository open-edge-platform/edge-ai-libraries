# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Parsing of the built-in pipeline definitions in ``pipelines/*.yaml``."""

import logging

import yaml

from graph import Graph
from internal_types import (
    InternalPipeline,
    InternalPipelineSource,
    InternalPipelineType,
    InternalVariant,
)
from pipelines.loader import PipelineLoader
from utils import (
    generate_unique_id,
    get_current_timestamp,
    load_thumbnail_as_base64,
)

logger = logging.getLogger(__name__)


def parse_predefined_pipelines() -> list[InternalPipeline]:
    """
    Parse every built-in vision and time-series pipeline definition.

    All YAML variants are returned as read-only, whether or not this host can
    run them; filtering by hardware is left to the reader. Audio, unknown and
    unreadable definitions are skipped.

    Returns:
        list[InternalPipeline]: Pipelines with advanced and simple graphs.

    Raises:
        ValueError: If a pipeline name, variant name or variant
            pipeline_description is empty.
    """
    # Get the pipelines directory for resolving relative thumbnail paths
    pipelines_base_path = PipelineLoader.get_pipelines_directory()
    predefined_pipelines: list[InternalPipeline] = []

    for config_path in PipelineLoader.list():
        try:
            config = PipelineLoader.config(config_path)
        except (OSError, UnicodeError, yaml.YAMLError):
            logger.warning("Skipping unreadable pipeline config: %s", config_path)
            continue
        if not isinstance(config, dict):
            logger.warning("Skipping non-mapping pipeline config: %s", config_path)
            continue
        pipeline_type_str = config.get("type", InternalPipelineType.VISION.value)
        if pipeline_type_str == InternalPipelineType.AUDIO.value:
            continue
        if pipeline_type_str not in (
            InternalPipelineType.VISION.value,
            InternalPipelineType.TIME_SERIES.value,
        ):
            logger.warning("Skipping unknown pipeline type in: %s", config_path)
            continue
        pipeline_type = InternalPipelineType(pipeline_type_str)

        pipeline_name = config.get("name", "").strip()
        if not pipeline_name:
            raise ValueError(f"Pipeline name cannot be empty in config: {config_path}")

        pipeline_description = config.get("definition", "")
        # Description can be empty, no validation needed

        # Set timestamps for predefined pipelines
        current_time = get_current_timestamp()

        variants_config = config.get("variants", [])
        variants_list = []

        # Collect existing variant IDs for collision check
        existing_variant_ids: list[str] = []

        # Parse each variant
        for variant_config in variants_config:
            variant_name = variant_config.get("name", "").strip()
            if not variant_name:
                raise ValueError(
                    f"Variant name cannot be empty in pipeline '{pipeline_name}'"
                )

            variant_pipeline_desc = variant_config.get(
                "pipeline_description", ""
            ).strip()
            if not variant_pipeline_desc:
                raise ValueError(
                    f"Variant pipeline_description cannot be empty for variant '{variant_name}' in pipeline '{pipeline_name}'"
                )

            # Parse variant pipeline description into advanced graph
            variant_graph = Graph.from_pipeline_description(variant_pipeline_desc)
            variant_graph.set_cpu_pinning(variant_config.get("cpu_pinning", []))

            # Generate simple view for variant
            variant_simple_graph = variant_graph.to_simple_view()

            # Generate variant ID from variant name
            variant_id = generate_unique_id(variant_name, existing_variant_ids)
            existing_variant_ids.append(variant_id)

            variants_list.append(
                InternalVariant(
                    id=variant_id,
                    name=variant_name,
                    read_only=True,  # All predefined variants are read-only
                    pipeline_graph=variant_graph,
                    pipeline_graph_simple=variant_simple_graph,
                    created_at=current_time,
                    modified_at=current_time,
                )
            )

        # Read tags from config, default to empty list
        tags = config.get("tags", [])
        if not isinstance(tags, list):
            tags = []

        # Load thumbnail if specified, using pipelines directory as base path
        thumbnail_path = config.get("thumbnail", "")
        thumbnail_base64 = load_thumbnail_as_base64(
            thumbnail_path, pipeline_name, base_path=pipelines_base_path
        )

        # Get existing pipeline IDs for collision check
        existing_pipeline_ids = [p.id for p in predefined_pipelines]

        # Generate pipeline ID from pipeline name
        pipeline_id = generate_unique_id(pipeline_name, existing_pipeline_ids)

        predefined_pipelines.append(
            InternalPipeline(
                id=pipeline_id,
                name=pipeline_name,
                description=pipeline_description,
                source=InternalPipelineSource.PREDEFINED,
                type=pipeline_type,
                tags=tags,
                variants=variants_list,
                thumbnail=thumbnail_base64,
                created_at=current_time,
                modified_at=current_time,
            )
        )
    logger.debug("Loaded predefined pipelines: %s", predefined_pipelines)
    return predefined_pipelines
