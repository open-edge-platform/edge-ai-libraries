# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

from dataclasses import dataclass

from fastapi import Query
from fastapi.responses import Response

TOTAL_COUNT_HEADER = "X-Total-Count"


@dataclass
class PageParams:
    limit: int | None
    offset: int


def page_params(
    limit: int | None = Query(None, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> PageParams:
    return PageParams(limit=limit, offset=offset)


def set_total_count(response: Response, total: int) -> None:
    response.headers[TOTAL_COUNT_HEADER] = str(total)
