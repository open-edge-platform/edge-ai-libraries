# Copyright (C) 2025 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

from .document_processing import process_document_router
from .health import check_health_router
from .telemetry import telemetry_router
from .video_management import (
    delete_video_router,
    download_video_router,
    get_frame_router,
    list_videos_router,
    update_video_router,
)
from .live_streams import live_streams_router
from .video_processing import (
    batch_ingest_router,
    ingest_image_router,
    process_minio_video_router,
    upload_and_process_video_router,
)

__all__ = [
    "check_health_router",
    "process_document_router",
    "process_minio_video_router",
    "upload_and_process_video_router",
    "batch_ingest_router",
    "ingest_image_router",
    "list_videos_router",
    "download_video_router",
    "get_frame_router",
    "delete_video_router",
    "update_video_router",
    "live_streams_router",
    "telemetry_router",
]
