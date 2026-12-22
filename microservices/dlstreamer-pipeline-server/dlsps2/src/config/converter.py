# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""
Converts a :class:`~config.models.PipelineConfig` into a concrete GStreamer
pipeline description string suitable for :meth:`~core.pipeline_manager.PipelineManager.start`.

Supported parameter formats (``config.parameters.properties.<key>.element.format``)
------------------------------------------------------------------------------------
``element-properties`` (default)
    If the runtime parameter value is a ``dict``, each of its keys is
    injected as a literal ``property=value`` token (the ``element.property``
    remap, if any, is ignored since the dict keys are themselves already
    literal property names). If the value is a scalar, it is injected as
    ``<element.property or param_name>=value``.
``json``
    The runtime parameter value (scalar or ``dict``) is JSON-encoded and
    injected as a single ``<element.property or param_name>=<json>`` token.
    Mirrors DLSPS 1.0's ``format: json`` (e.g. a ``kwarg`` property on a
    ``gvapython`` element).
(anything else, including no format)
    The runtime parameter value is injected as-is as a single
    ``<element.property or param_name>=value`` token (direct substitution).

``element`` may also be a list of the mappings described above, in which
case the same runtime parameter value is applied to every element in the
list (e.g. one ``device`` parameter setting a property on both a ``source``
and a ``metaconvert`` element).

Property injection locates the element whose ``name=<element_name>``
attribute appears in the pipeline string, removes any value the pipeline
definition already sets for that property, then appends the property token
before the next ``!`` separator (or end-of-string), so the request value wins.

Schema defaults and inline templates (DLSPS 1.0 parity)
-------------------------------------------------------
A ``default`` on a parameter is used when the request omits it; a string
default may reference environment variables as ``{env[NAME]}`` and is dropped
if the variable is not set. The pipeline string may also reference request
values inline as Jinja2 expressions, e.g.
``video/x-raw,width={{ parameters.width }}``. Inline values must be numbers,
booleans or strings without whitespace, ``!``, quotes or backslashes, so a
request cannot add elements or properties to the pipeline.

Note
----
Source substitution (``{auto_source}``) and destination/publisher injection
(MQTT, OPC-UA, InfluxDB, S3, RTSP) are handled separately by
:mod:`config.compat` via :func:`~config.compat.apply_source` and
:func:`~config.compat.apply_destination`.
"""

from __future__ import annotations

import json
import logging
import os
import re
import string
from typing import Any

from jinja2 import StrictUndefined, TemplateError, Undefined
from jinja2.sandbox import SandboxedEnvironment

from config.models import PipelineConfig, PipelineParameterElement, PipelineParameterProperty

logger = logging.getLogger(__name__)

_TEMPLATE_MARKERS = ("{{", "{%", "{#")

# Jinja tags, or 1.0-style fields such as {models[x][y][network]}; lowercase so caps like {NV12} don't match.
_PLACEHOLDER_RE = re.compile(r"\{\{|\{%|\{#|\{[a-z_][a-z0-9_]*(?:\[[^\]\s]*\])*\}")

# Characters that would let an inline value add elements or properties to the pipeline.
_UNSAFE_INLINE_RE = re.compile(r"[\s!\"'\\]")

_NO_DEFAULT = object()

# Matches the end of a named element's token block, i.e. the ``!`` that follows
# the element whose ``name=<target>`` attribute we just found, or end-of-string.
# Group 1 captures everything from the start of the element up to (but not
# including) the trailing ``!`` / end.
_ELEMENT_BLOCK_RE = re.compile(
    r"((?:^|(?<=!))\s*\S[^!]*?\bname\s*=\s*{name}\b[^!]*?)(\s*!|\s*$)",
    re.DOTALL,
)

# Characters that end or alter an unquoted value in gst_parse_launch.
_NEEDS_QUOTING_RE = re.compile(r"[\s!\"'\\]")

# The ``=value`` part of a property token: double-quoted (with escapes), single-quoted or bare.
_PROP_VALUE_RE = r"""\s*=\s*(?:"(?:[^"\\]|\\.)*"|'[^']*'|[^\s!]+)"""


def _format_value(value: Any) -> str:
    """Render *value* as a gst_parse_launch property value, quoting strings that would not parse as-is.

    Unquoted, an empty value lets the parser take the following ``!`` as the value (leaving the element
    unlinked), and whitespace or quotes split the value into stray tokens.
    """
    if not isinstance(value, str) or (value and not _NEEDS_QUOTING_RE.search(value)):
        return str(value)
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _find_element(pipeline: str, element_name: str) -> re.Match | None:
    """Find the element with ``name=<element_name>``; group 1 is its block up to the next ``!``."""
    pattern = re.compile(
        r"((?:^|(?<=!))\s*\S[^!]*?\bname\s*=\s*" + re.escape(element_name) + r"\b[^!]*)(\s*!|\s*$)",
        re.DOTALL,
    )
    return pattern.search(pipeline)


def _inject_element_property(pipeline: str, element_name: str, prop: str, value: Any) -> str:
    """Return *pipeline* with ``prop=value`` set on the named element block.

    A value for *prop* already in the pipeline definition is replaced, so the
    request wins as in DLSPS 1.0 (``gst_parse_launch`` would otherwise keep the
    first of two values for construct properties such as gvametapublish's).
    If the element is not found, the pipeline string is returned unchanged.
    """
    match = _find_element(pipeline, element_name)
    if not match:
        return pipeline

    block, replaced = re.subn(r"\s+" + re.escape(prop) + _PROP_VALUE_RE, "", match.group(1))
    if replaced:
        logger.info(
            "Request value for %r overrides the one set on element %r in the pipeline definition",
            prop,
            element_name,
        )
    prop_token = f" {prop}={_format_value(value)}"
    return (
        pipeline[: match.start(1)] + block.rstrip() + prop_token + " " + pipeline[match.end(1):].lstrip()
    )


def _apply_parameter_to_element(
    pipeline: str,
    element: PipelineParameterElement,
    param_name: str,
    param_value: Any,
) -> str:
    """Inject one runtime parameter value into one target element.

    Honors ``element.format`` (``element-properties`` / ``json`` / direct
    substitution) and ``element.property`` (remaps the request's parameter
    name to a different literal GStreamer property name; ignored for
    ``element-properties`` dict values, whose own keys are already literal
    property names).
    """
    if element.format == "element-properties" and isinstance(param_value, dict):
        for prop, val in param_value.items():
            pipeline = _inject_element_property(
                pipeline, element_name=element.name, prop=prop, value=val
            )
        return pipeline

    prop_name = element.property or param_name

    if element.format == "json":
        pipeline = _inject_element_property(
            pipeline, element_name=element.name, prop=prop_name, value=json.dumps(param_value)
        )
    else:
        # Covers "element-properties" with a scalar value, plus any other
        # (or unset) format: inject the value as-is under prop_name.
        pipeline = _inject_element_property(
            pipeline, element_name=element.name, prop=prop_name, value=param_value
        )
    return pipeline


def _resolve_default(name: str, prop: PipelineParameterProperty) -> Any:
    """Return the schema default for *prop*, expanding ``{env[NAME]}`` like DLSPS 1.0, or ``_NO_DEFAULT``."""
    if "default" not in prop.model_fields_set:
        return _NO_DEFAULT
    value = prop.default
    if not isinstance(value, str):
        return value
    try:
        expanded = string.Formatter().vformat(value, [], {"env": os.environ})
    except (KeyError, IndexError, ValueError, AttributeError):
        logger.info("Default for parameter %r references an unset variable; using the element default", name)
        return _NO_DEFAULT
    if (prop.model_extra or {}).get("type") == "string":
        return expanded
    try:
        return json.loads(expanded)
    except ValueError:
        return expanded


def _with_defaults(config: PipelineConfig, parameters: dict[str, Any] | None) -> dict[str, Any]:
    merged = dict(parameters or {})
    if config.parameters is None:
        return merged
    for name, prop in config.parameters.properties.items():
        if name not in merged:
            value = _resolve_default(name, prop)
            if value is not _NO_DEFAULT:
                merged[name] = value
    return merged


def _inline_value(value: Any) -> Any:
    """Jinja ``finalize`` hook: allow only values that cannot change the pipeline structure."""
    if isinstance(value, Undefined):
        return str(value)  # StrictUndefined raises UndefinedError here
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        if _UNSAFE_INLINE_RE.search(value):
            raise ValueError(
                f"Value {value!r} cannot be used inline in the pipeline: "
                "whitespace, '!', quotes and backslashes are not allowed."
            )
        return value
    raise ValueError(f"A {type(value).__name__} value cannot be used inline in the pipeline.")


_TEMPLATE_ENV = SandboxedEnvironment(undefined=StrictUndefined, finalize=_inline_value, autoescape=False)


def _render_inline_template(pipeline: str, context: dict[str, Any]) -> str:
    if not any(marker in pipeline for marker in _TEMPLATE_MARKERS):
        return pipeline
    try:
        return _TEMPLATE_ENV.from_string(pipeline).render(context)
    except TemplateError as exc:
        raise ValueError(f"Cannot render the pipeline template: {exc}") from exc


def check_no_placeholders(pipeline: str) -> None:
    """Raise ``ValueError`` if *pipeline* still contains a template placeholder that was not filled in."""
    match = _PLACEHOLDER_RE.search(pipeline)
    if match:
        raise ValueError(
            f"The pipeline still contains the unresolved placeholder {match.group(0)!r}. "
            "Use {{ parameters.<name> }} with a value in the request or a schema default, "
            "or map the parameter to an element property."
        )


def build_pipeline_string(
    config: PipelineConfig,
    parameters: dict[str, Any] | None = None,
    request: dict[str, Any] | None = None,
) -> str:
    """Build a GStreamer launch string from a :class:`PipelineConfig`.

    Args:
        config:     A validated pipeline configuration entry.
        parameters: Optional runtime parameter overrides.  Keys must match
                    parameter names declared in ``config.parameters.properties``.
                    Unknown keys are ignored. Schema defaults fill in the
                    parameters that are omitted.
        request:    Optional full request body (source/destination/tags),
                    available to inline templates next to ``parameters``.

    Returns:
        A GStreamer pipeline description string ready to pass to
        ``gst-launch-1.0`` or :func:`Gst.parse_launch`.

    Raises:
        ValueError: If an inline template cannot be rendered, e.g. it
                    references a parameter that has neither a value nor a
                    default, or a value is unsafe to insert inline.

    Note:
        Source substitution and destination injection are not performed here.
        Call :func:`~config.compat.apply_source` and
        :func:`~config.compat.apply_destination` after this function.
    """
    parameters = _with_defaults(config, parameters)
    pipeline = _render_inline_template(config.pipeline, {**(request or {}), "parameters": parameters})

    if parameters and config.parameters and config.parameters.properties:
        for param_name, param_value in parameters.items():
            prop_def = config.parameters.properties.get(param_name)
            if prop_def is None or prop_def.element is None:
                continue

            elements = (
                prop_def.element
                if isinstance(prop_def.element, list)
                else [prop_def.element]
            )
            for element in elements:
                pipeline = _apply_parameter_to_element(pipeline, element, param_name, param_value)

    return pipeline
