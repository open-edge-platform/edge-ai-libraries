# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""
JSON-safe conversion of the job status dataclasses, driven by their type hints.

Enums are stored by value, datetimes as ISO 8601 strings and graphs in their
public dict form. Decoding ignores keys the dataclass does not know and lets
missing keys fall back to the dataclass defaults, so stored payloads survive
fields being added or removed.
"""

import dataclasses
import types
from datetime import datetime
from enum import Enum
from functools import cache
from typing import Any, Literal, Union, cast, get_args, get_origin, get_type_hints

from graph import Graph

_PRIMITIVES = (str, int, float, bool)


def encode(obj: object) -> object:
    """
    Convert a job status object into a structure ``json.dumps`` accepts.

    Args:
        obj: Dataclass instance, or any value nested in one.

    Returns:
        object: Dicts, lists, strings, numbers, booleans and None only.

    Raises:
        TypeError: If a value has a type the codec cannot represent.
    """
    if obj is None or (isinstance(obj, _PRIMITIVES) and not isinstance(obj, Enum)):
        return obj
    if isinstance(obj, Enum):
        return encode(obj.value)
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, Graph):
        return obj.to_dict()
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {
            field.name: encode(getattr(obj, field.name))
            for field in dataclasses.fields(obj)
        }
    if isinstance(obj, (list, tuple)):
        return [encode(item) for item in obj]
    if isinstance(obj, dict):
        return {str(key): encode(value) for key, value in obj.items()}
    raise TypeError(f"Cannot encode value of type {type(obj).__name__}")


def decode[T](cls: type[T], data: object) -> T:
    """
    Rebuild an object of the given type from the output of ``encode``.

    Args:
        cls: Target type, usually a job status dataclass.
        data: JSON-safe structure produced by ``encode``.

    Returns:
        T: The rebuilt object.

    Raises:
        TypeError: If the target type is not supported or required fields are missing.
        ValueError: If a value does not fit its target type (e.g. an unknown enum value).
    """
    return cast(T, _decode(cls, data))


def _decode(hint: Any, data: object) -> object:
    if data is None or hint is Any or hint is object:
        return data
    origin = get_origin(hint)
    if origin is Union or origin is types.UnionType:
        return _decode_union(get_args(hint), data)
    if origin is Literal:
        return data
    if origin is list:
        (item_hint,) = get_args(hint) or (Any,)
        return [_decode(item_hint, item) for item in cast(list, data)]
    if origin is dict:
        _, value_hint = get_args(hint) or (Any, Any)
        return {
            key: _decode(value_hint, value) for key, value in cast(dict, data).items()
        }
    if hint is Graph:
        return Graph.from_dict(cast(dict, data))
    if isinstance(hint, type) and issubclass(hint, Enum):
        return hint(data)
    if hint is datetime:
        return datetime.fromisoformat(cast(str, data))
    if dataclasses.is_dataclass(hint) and isinstance(hint, type):
        return _decode_dataclass(hint, cast(dict, data))
    if hint is float and isinstance(data, int) and not isinstance(data, bool):
        return float(data)
    if hint in _PRIMITIVES or hint in (list, dict):
        return data
    raise TypeError(f"Cannot decode into type {hint!r}")


def _decode_union(args: tuple[Any, ...], data: object) -> object:
    candidates = [arg for arg in args if arg is not type(None)]
    if len(candidates) == 1:
        return _decode(candidates[0], data)
    for candidate in candidates:
        try:
            return _decode(candidate, data)
        except (TypeError, ValueError, KeyError):
            continue
    raise TypeError(f"No member of {args!r} accepts {data!r}")


def _decode_dataclass(cls: type, data: dict) -> object:
    hints = _type_hints(cls)
    kwargs = {
        field.name: _decode(hints[field.name], data[field.name])
        for field in dataclasses.fields(cls)
        if field.init and field.name in data
    }
    return cls(**kwargs)


@cache
def _type_hints(cls: type) -> dict[str, Any]:
    return get_type_hints(cls)
