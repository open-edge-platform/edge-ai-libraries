# Copyright (C) 2025 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import io
import math
import os
import re
import zipfile
import shutil
from typing import Any, Optional, Tuple
from fastapi import HTTPException
from .logging import logger
from .zip_safety import validate_zip_contents_within_target  # noqa: F401  (re-exported)


def sanitize_path_part(value: str, field_name: str, strict: bool = False) -> str:
    """Validate and sanitize a user-supplied value that will be used as a
    directory name.

    strict=False (default): For model name field. Allows letters, numbers, periods,
    underscores, hyphens, and spaces. Spaces are normalized to underscores.

    strict=True: For technical identifiers (provider, framework, precision).
    Allows only letters, numbers, underscores, and hyphens, and must start
    with a letter or digit.
    """
    stripped = value.strip()

    if not stripped:
        raise HTTPException(
            status_code=400,
            detail=f"{field_name} must not be empty.",
        )

    if strict:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", stripped):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"{field_name} may contain only letters, numbers, "
                    "underscores, and hyphens, and must start with a letter or digit."
                ),
            )
        return stripped

    if not re.fullmatch(r"[A-Za-z0-9._ -]+", stripped):
        raise HTTPException(
            status_code=400,
            detail=(
                f"{field_name} may contain only letters, numbers, periods, "
                "underscores, hyphens, and spaces."
            ),
        )

    if (stripped.startswith(".") or stripped.endswith(".") or ".." in stripped):
        raise HTTPException(
            status_code=400,
            detail=(
                f"{field_name} must not start or end with a period "
                "or contain consecutive periods."
            ),
        )

    # Normalize spaces for filesystem-friendly directory names.
    return stripped.replace(" ", "_")


def validate_zip_file(content: bytes) -> None:
    if not zipfile.is_zipfile(io.BytesIO(content)):
        raise HTTPException(
            status_code=400,
            detail="Uploaded file is not a valid ZIP archive.",
        )


def cleanup_model_directory(model_dir_path: str):
    subdirs = [
        os.path.join(model_dir_path, d)
        for d in os.listdir(model_dir_path)
        if os.path.isdir(os.path.join(model_dir_path, d))
    ]
    if not os.listdir(model_dir_path) or all(not os.listdir(d) for d in subdirs):
        try:
            logger.warning(
                f"No files found in the directory {model_dir_path}. Removing empty directory."
            )
            shutil.rmtree(model_dir_path)

        except OSError as e:
            logger.error(f"Failed to remove empty directory {model_dir_path}: {str(e)}")


def get_hub_config_keys(plugin, hub: str) -> list[dict]:
        """
        Extract and serialize configuration keys for a given hub/plugin directly via hub_config_keys(hub).
        """
        hub_config_fn = getattr(plugin, "hub_config_keys", None)
        if not callable(hub_config_fn):
            return []
        try:
            # Connection/configuration keys the plugin understands. These can be
            # overridden per request via the 'override_credentials' field of
            # POST /models/download; environment variables remain the fallback default.
            raw_keys = hub_config_fn(hub)
            return [
                {
                    "name": key.name,
                    "description": getattr(key, "description", ""),
                    "sensitive": getattr(key, "is_sensitive", getattr(key, "sensitive", False)),
                    "required": getattr(key, "required", False),
                    "group": getattr(key, "group", None),
                }
                for key in raw_keys
            ]
        except Exception:
            # Handles mocks or unconfigured test plugins gracefully
            return []


def parse_bool(value: Any, ignore_empty: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    value = value or ""
    if ignore_empty and not value:
        return True
    return str(value).lower() in ("true", "1", "yes", "on")


# Floats such as 0.5750000000000001 need a tolerance for exact numeric matches.
NUMERIC_TOLERANCE = 1e-9


def _validate_bound(name: str, bound: Any, minimum: float, maximum: Optional[float], integer: bool) -> Any:
    """Return ``bound`` (whole-number floats become ints when ``integer``) or raise ValueError."""
    if integer and isinstance(bound, float) and bound.is_integer():
        bound = int(bound)
    try:
        valid = (not isinstance(bound, bool)
                 and isinstance(bound, int if integer else (int, float))
                 and math.isfinite(bound)
                 and bound >= minimum
                 and (maximum is None or bound <= maximum))
    except OverflowError:  # ints too large to convert to float
        valid = False
    if not valid:
        limit = f"between {minimum} and {maximum}" if maximum is not None else f"greater than or equal to {minimum}"
        raise ValueError(f"{name} must be {'an integer' if integer else 'a number'} {limit}.")
    return bound


def parse_numeric_range(name: str, value: Any, minimum: float, maximum: Optional[float] = None,
                        integer: bool = False) -> Optional[Tuple[Optional[float], Optional[float]]]:
    """Parse a number or {"min", "max"} filter into inclusive (min, max) bounds.

    Every given bound must be finite and within ``minimum``..``maximum`` (no upper limit when
    ``maximum`` is None); ``integer=True`` accepts whole numbers (including floats like 5.0) and rejects fractional values.
    """
    if value is None:
        return None
    if isinstance(value, dict):
        if not value.keys() <= {"min", "max"}:
            raise ValueError(f"{name} range accepts only 'min' and 'max'.")
        low, high = value.get("min"), value.get("max")
    else:
        low = high = value
    if low is None and high is None:
        raise ValueError(f"{name} range needs 'min' and/or 'max'.")
    low, high = (None if bound is None else _validate_bound(name, bound, minimum, maximum, integer)
                 for bound in (low, high))
    if low is not None and high is not None and low > high:
        raise ValueError(f"{name} 'min' must not be greater than 'max'.")
    return low, high


def in_numeric_range(value: Any, bounds: Tuple[Optional[float], Optional[float]]) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    low, high = bounds
    return (low is None or value >= low - NUMERIC_TOLERANCE) and (high is None or value <= high + NUMERIC_TOLERANCE)