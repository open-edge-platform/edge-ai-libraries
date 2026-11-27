# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

from fastapi import HTTPException, Request


async def require_voice_available(request: Request) -> None:
    if not getattr(request.app.state, "voice_available", False):
        raise HTTPException(
            503,
            "Voice is unavailable because initialization failed. See server logs.",
        )
