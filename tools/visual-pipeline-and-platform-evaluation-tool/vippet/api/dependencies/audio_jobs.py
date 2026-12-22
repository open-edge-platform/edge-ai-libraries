# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request

from managers.audio_pipeline_job_manager import AudioPipelineJobManager

AudioJobManagerFactory = Callable[[], AudioPipelineJobManager]

_factory: AudioJobManagerFactory | None = None


def configure_audio_pipeline_job_manager_factory(
    factory: AudioJobManagerFactory,
) -> None:
    global _factory
    _factory = factory


async def require_voice_available(request: Request) -> None:
    if not getattr(request.app.state, "voice_available", False):
        raise HTTPException(
            503,
            "Voice is unavailable because initialization failed. See server logs.",
        )


def get_audio_pipeline_job_manager(
    _available: Annotated[None, Depends(require_voice_available)] = None,
) -> AudioPipelineJobManager:
    if _factory is None:
        raise RuntimeError("Audio pipeline job manager is not configured")
    return _factory()


async def shutdown_audio_pipeline_job_manager() -> None:
    manager = AudioPipelineJobManager._instance
    if manager is not None and getattr(manager, "_initialized", False):
        await manager.shutdown()


def _reset_audio_pipeline_job_manager_for_tests() -> None:
    global _factory
    with AudioPipelineJobManager._instance_lock:
        _factory = None
        AudioPipelineJobManager._instance = None
