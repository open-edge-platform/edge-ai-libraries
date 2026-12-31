# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

from dataclasses import dataclass

from fastapi import Query
from fastapi.responses import Response

TOTAL_COUNT_HEADER = "X-Total-Count"


@dataclass
class PageParams:
    """Requested window of a list; ``limit`` None means all remaining items."""

    limit: int | None
    offset: int


def page_params(
    limit: int | None = Query(None, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> PageParams:
    """
    Read the paging query parameters; used as a FastAPI dependency.

    Args:
        limit: Maximum number of items, 1 to 500, or None for all.
        offset: Number of items to skip.

    Returns:
        PageParams: The requested window.
    """
    return PageParams(limit=limit, offset=offset)


def set_total_count(response: Response, total: int) -> None:
    """
    Report the number of matching items in the ``X-Total-Count`` header.

    Args:
        response: Response of the list endpoint.
        total: Number of matching items, ignoring limit and offset.
    """
    response.headers[TOTAL_COUNT_HEADER] = str(total)
