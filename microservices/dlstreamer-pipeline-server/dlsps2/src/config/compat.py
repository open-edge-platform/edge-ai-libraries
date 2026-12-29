# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""
Compatibility layer that translates the legacy DL Streamer Pipeline Server
request body (source / destination / parameters) into a concrete GStreamer
pipeline string.

Supported translations
----------------------
Source
  ``type=uri``
      Replaces the ``{auto_source}`` placeholder in the pipeline template with
      ``urisourcebin uri=<uri>``.  Works for ``file://``, ``rtsp://``,
      ``http://`` and any other URI scheme supported by GStreamer.

Destination - metadata
  ``type=file``
      Injects ``method=file file-path=<path> [file-format=<format>]`` into the
      ``gvametapublish name=destination`` element already present in the
      pipeline template.
  ``type=kafka``
      Injects ``method=kafka address=<host> topic=<topic>``, where ``host`` is
      the ``host:port`` bootstrap server, matching the DLSPS 1.0 request.
      Both ``host`` and ``topic`` are required.

Destination - frame
  ``type=rtsp``
      Replaces ``appsink name=appsink`` in the pipeline template with an
      encode + ``rtspclientsink`` chain that pushes to an RTSP server at
      ``rtsp://<RTSP_HOST>:<RTSP_PORT>/<path>``.  The RTSP server host and
      port are read from the ``RTSP_HOST`` (default ``localhost``) and
      ``RTSP_PORT`` (default ``8554``) environment variables.

      The chain added is::

          videoconvert ! [gvawatermark [displ-cfg=<overlay-properties>] !] \
              openh264enc bitrate=<encode-bitrate> [gop-size=<encode-gop-size>] ! \
              h264parse ! rtspclientsink name=rtsp_sink \
              location=rtsp://<host>:<port>/<path>

      ``overlay`` (default true) and ``overlay-properties`` control the
      ``gvawatermark`` stage; ``encode-bitrate`` is in bits/s (default
      4000000) and ``encode-gop-size`` is the number of frames between
      keyframes, matching the DLSPS 1.0 RTSP destination options.

      A compatible RTSP server (e.g. MediaMTX) must be reachable at that
      address to accept the push stream.
  ``type=webrtc``
      Replaces ``appsink name=appsink`` in the pipeline template with an
      encode + ``whipclientsink`` chain that publishes to a WHIP signaling
      server at ``<WEBRTC_SIGNALING_SERVER>/<peer-id>/whip``.  The signaling
      server base URL is read from the ``WEBRTC_SIGNALING_SERVER`` environment
      variable (default ``http://mediamtx-server:8889``), matching the legacy
      DLSPS ``server/arguments.py`` convention.

      The chain added is::

          videoconvert ! [gvawatermark [displ-cfg=<overlay-properties>] !] \
              openh264enc name=h264enc bitrate=<bitrate * 1000> ! \
              video/x-h264,profile=baseline ! \
              whipclientsink name=webrtc_sink \
              signaller::whip-endpoint=<WEBRTC_SIGNALING_SERVER>/<peer-id>/whip

      ``bitrate`` is in kbit/s (default 2048), as in DLSPS 1.0.

      A WHIP-compatible signaling/relay server (e.g. MediaMTX) must be
      reachable at that address.  View the stream at
      ``<WEBRTC_SIGNALING_SERVER>/<peer-id>``.

  ``destination.frame`` may be a single object, or a list of objects to
  request more than one frame destination at once (e.g. a WebRTC preview
  *and* an S3 archive of the same stream).

Destination - metadata (Python elements)
  ``type=mqtt``
      Replaces ``appsink name=appsink`` with ``mqttsinkpy topic=<topic>``.
      ``topic`` is the MQTT topic . The MQTT broker is read from
      ``MQTT_HOST`` / ``MQTT_PORT`` env vars. Frames are included in the MQTT message when
      ``publish_frame`` is true.
  ``type=opcua``
      Replaces ``appsink name=appsink`` with ``opcuasinkpy variable=<path>``.
      OPC-UA connection details come from ``OPCUA_SERVER_*`` env vars.
  ``type=influx_write``
      Replaces ``appsink name=appsink`` with
      ``influxsinkpy bucket=<path> measurement=<format>``.
      InfluxDB connection details come from ``INFLUXDB_*`` env vars.

Destination - frame (Python elements)
  ``type=s3_write``
      Replaces ``appsink name=appsink`` with
      ``s3sinkpy bucket=<path>``.
      S3 connection details come from ``S3_STORAGE_*`` env vars.

Fanning out to multiple destinations
-------------------------------------
``mqtt``/``opcua``/``influx_write`` metadata destinations and
``rtsp``/``webrtc``/``s3_write`` frame destinations are all, ultimately,
terminal GStreamer sink elements that replace the single ``appsink`` in the
pipeline template — they cannot simply be chained with ``!``. When more than
one such destination is requested in the same call (e.g. an MQTT metadata
destination *and* a WebRTC frame destination, or two frame destinations in a
``destination.frame`` list), :func:`apply_destination` replaces ``appsink``
with a ``tee`` instead, giving each requested sink its own ``queue``-buffered
branch so a slow/stalled destination cannot block the others or the shared
upstream pipeline::

    ... ! tee name=dest_tee ! queue ! <sink 1>
    dest_tee. ! queue ! <sink 2>
    dest_tee. ! queue ! <sink 3>

When only one such destination is requested, ``appsink`` is still replaced
in-place with no ``tee`` involved, exactly as before.

``file``/``kafka`` metadata destinations inject properties into the existing
``gvametapublish name=destination`` element instead, and are therefore
completely independent of the ``appsink``/``tee`` fan-out above — they can be
freely combined with any frame/Python-element metadata destination.
"""

from __future__ import annotations

import logging
import os
import re
from typing import TYPE_CHECKING

from config.converter import _find_element, _format_value, _inject_element_property

if TYPE_CHECKING:
    from api.schema import DestinationConfig, SourceConfig

logger = logging.getLogger(__name__)

# Name of the gvametapublish element used in DLSPS pipeline templates.
_METAPUBLISH_ELEMENT = "destination"

# Matches the appsink element block including any trailing properties,
# e.g. "appsink name=appsink" or "appsink name=appsink sync=false".
_APPSINK_RE = re.compile(r"appsink\b[^!]*", re.IGNORECASE)

# Nothing in dlsps2 pulls from a leftover appsink; with defaults it would queue
# every frame and hold EOS forever (wait-on-eos=true), leaving the instance RUNNING.
_UNCONSUMED_APPSINK_PROPS = {"drop": "true", "max-buffers": "1", "wait-on-eos": "false"}

# RTSP server coordinates — override via environment variables.
_RTSP_HOST = os.environ.get("RTSP_HOST", "localhost")
_RTSP_PORT = os.environ.get("RTSP_PORT", "8554")

_WEBRTC_SIGNALING_SERVER = os.environ.get("WEBRTC_SIGNALING_SERVER", "http://mediamtx-server:8889").rstrip("/")

# DLSPS 1.0 path / peer-id pattern; also keeps the value from splicing extra elements into the pipeline.
_STREAM_ID_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9_/-]*[A-Za-z0-9])?$")


def _check_stream_id(value: str, field: str) -> str:
    if not _STREAM_ID_RE.match(value):
        raise ValueError(
            f"Invalid {field} {value!r}: use letters, digits, '_', '-' or '/' "
            "and start and end with a letter or digit."
        )
    return value


def _watermark_stage(overlay: bool, overlay_properties: dict | None) -> str:
    """Return the ``gvawatermark !`` stage for a frame destination, or ``""`` when overlay is off."""
    if not overlay:
        return ""
    if not overlay_properties:
        return "gvawatermark ! "
    displ_cfg = ",".join(
        f"{key}={str(value).lower() if isinstance(value, bool) else value}"
        for key, value in overlay_properties.items()
    )
    return f"gvawatermark displ-cfg={_format_value(displ_cfg)} ! "


def _rtsp_chain(
    path: str,
    *,
    overlay: bool = True,
    overlay_properties: dict | None = None,
    bitrate: int = 4000000,
    gop_size: int | None = None,
) -> str:
    """Build the [watermark +] encode + rtspclientsink chain for an RTSP frame destination.

    ``bitrate`` is in bits/s; ``gop_size`` is the number of frames between keyframes.
    """
    mount = _check_stream_id(path.lstrip("/"), "destination.frame.path")
    rtsp_url = f"rtsp://{_RTSP_HOST}:{_RTSP_PORT}/{mount}"
    gop = f" gop-size={int(gop_size)}" if gop_size else ""
    return (
        f"videoconvert ! {_watermark_stage(overlay, overlay_properties)}"
        f"openh264enc bitrate={int(bitrate)}{gop} ! "
        f"h264parse ! "
        f"rtspclientsink name=rtsp_sink location={rtsp_url}"
    )


def _webrtc_chain(
    peer_id: str,
    *,
    overlay: bool = True,
    overlay_properties: dict | None = None,
    bitrate: int = 2048,
) -> str:
    """Build the encode + whipclientsink chain for a WebRTC frame destination.

    ``gvawatermark`` is included only when ``overlay`` is true.  ``bitrate`` is
    in kbit/s.  A WHIP-compatible signaling/relay server (e.g. MediaMTX) must be
    reachable at the resulting endpoint.
    """
    mount = _check_stream_id(peer_id.strip("/"), "destination.frame.peer-id")
    whip_url = f"{_WEBRTC_SIGNALING_SERVER}/{mount}/whip"
    return (
        f"videoconvert ! {_watermark_stage(overlay, overlay_properties)}"
        f"openh264enc complexity=low name=h264enc bitrate={int(bitrate) * 1000} ! "
        f"video/x-h264,profile=baseline ! "
        f"whipclientsink name=webrtc_sink signaller::whip-endpoint={whip_url}"
    )


def _replace_appsink_with_chains(pipeline: str, chains: list[str]) -> str:
    """Replace the pipeline's single ``appsink`` with one or more sink chains.

    - Zero chains: no-op, pipeline is returned unchanged.
    - One chain: ``appsink`` is replaced in-place, exactly as in the
      single-destination implementation this replaces -- no ``tee`` is
      introduced, so single-destination pipelines are unaffected.
    - Two or more chains: ``appsink`` is replaced with a ``tee`` and each
      chain is attached to its own ``queue``-buffered branch, e.g.::

          tee name=dest_tee ! queue ! <chains[0]>
          dest_tee. ! queue ! <chains[1]>
          dest_tee. ! queue ! <chains[2]>

      The per-branch ``queue`` means a slow or stalled destination applies
      backpressure only to its own branch, not to the other destinations or
      the shared upstream pipeline.

    Raises:
        ValueError: If the pipeline has no ``appsink`` to replace, so the
                    requested destination(s) cannot be attached.
    """
    if not chains:
        return pipeline

    if len(chains) == 1:
        replacement = chains[0]
    else:
        tee_name = "dest_tee"
        branches = [f"tee name={tee_name} ! queue ! {chains[0]}"]
        branches.extend(f"{tee_name}. ! queue ! {chain}" for chain in chains[1:])
        replacement = " ".join(branches)

    replaced, n = _APPSINK_RE.subn(replacement, pipeline, count=1)
    if n == 0:
        raise ValueError(
            "The requested destination needs an 'appsink' in the pipeline definition to attach to "
            f"({', '.join(chain.split()[0] for chain in chains)}); either add one or drop the "
            "destination from the request and configure the sink in the pipeline definition."
        )

    if len(chains) == 1:
        logger.debug("Replaced appsink with: %s", chains[0])
    else:
        logger.info(
            "Replaced appsink with a %d-way tee fan-out (%s)",
            len(chains),
            ", ".join(chain.split()[0] for chain in chains),
        )
    return replaced


def _release_unconsumed_appsink(pipeline: str) -> str:
    """Add properties to an appsink no destination replaced so it can't stall the pipeline.

    Properties already set in the template are left untouched.
    """
    match = _APPSINK_RE.search(pipeline)
    if not match:
        return pipeline

    block = match.group(0).rstrip()
    trailing = match.group(0)[len(block):]
    for prop, value in _UNCONSUMED_APPSINK_PROPS.items():
        if not re.search(rf"\b{re.escape(prop)}\s*=", block):
            block += f" {prop}={value}"
    return pipeline[: match.start()] + block + trailing + pipeline[match.end():]


def apply_source(pipeline: str, source: SourceConfig | None) -> str:
    """Replace the ``{auto_source}`` placeholder with the appropriate GStreamer source.

    If the pipeline template does not contain ``{auto_source}`` this function
    is a no-op and returns the pipeline unchanged.

    Args:
        pipeline: GStreamer pipeline description string (may contain
                  ``{auto_source}``).
        source:   Source configuration from the request body.

    Returns:
        Pipeline string with ``{auto_source}`` substituted.

    Raises:
        ValueError: If the template requires a source but none was provided, or
                    the requested source type is not supported.
    """
    if "{auto_source}" not in pipeline:
        return pipeline

    if source is None:
        raise ValueError(
            "Pipeline template contains {auto_source} but no source was provided in the request."
        )

    src_type = (source.type or "uri").lower()

    if src_type == "uri":
        if not source.uri:
            raise ValueError("source.type='uri' requires source.uri to be set.")
        src_element = f"urisourcebin uri={source.uri}"
    else:
        raise ValueError(
            f"Unsupported source type {src_type!r}. "
            "Currently supported: 'uri'."
        )

    logger.debug("Substituting {auto_source} with: %s", src_element)
    return pipeline.replace("{auto_source}", src_element)


def _as_list(value):
    """Normalize a value that may be ``None``, a single item, or a list."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def apply_destination(pipeline: str, destination: DestinationConfig | None) -> str:
    """Configure destination elements already present in the pipeline template.

    ``file``/``kafka`` metadata destinations inject properties directly into
    the ``gvametapublish name=destination`` element already present in the
    pipeline template.

    Every other destination type (``mqtt``/``opcua``/``influx_write``
    metadata, and ``rtsp``/``webrtc``/``s3_write`` frame — one or more, via
    ``destination.frame`` being a single object or a list) is a terminal sink
    element that replaces the pipeline's ``appsink``. These are collected
    first and applied together via :func:`_replace_appsink_with_chains`: a
    single requested sink replaces ``appsink`` in-place as before, and two or
    more are fanned out through a ``tee`` so, for example, an MQTT metadata
    destination and a WebRTC frame preview can both run concurrently from the
    same pipeline.

    If no such sink is requested, the template's ``appsink`` is kept but made
    non-blocking via :func:`_release_unconsumed_appsink`.

    Args:
        pipeline:    GStreamer pipeline description string.
        destination: Destination configuration from the request body.

    Returns:
        Pipeline string with destination element properties/sinks injected.
    """
    if destination is None:
        return _release_unconsumed_appsink(pipeline)

    sink_chains: list[str] = []

    # ------------------------------------------------------------------
    # Metadata destination
    # ------------------------------------------------------------------
    if destination.metadata is not None:
        meta = destination.metadata
        dest_type = (meta.type or "").lower()

        if dest_type in ("file", "kafka") and not _find_element(pipeline, _METAPUBLISH_ELEMENT):
            raise ValueError(
                f"metadata destination type {dest_type!r} needs a "
                f"'gvametapublish name={_METAPUBLISH_ELEMENT}' element in the pipeline definition."
            )

        if dest_type == "file":
            pipeline = _inject_element_property(pipeline, _METAPUBLISH_ELEMENT, "method", "file")
            if meta.path:
                pipeline = _inject_element_property(pipeline, _METAPUBLISH_ELEMENT, "file-path", meta.path)
            fmt = meta.format or "json-lines"
            pipeline = _inject_element_property(pipeline, _METAPUBLISH_ELEMENT, "file-format", fmt)

        elif dest_type == "mqtt":
            # Use Python mqttsinkpy element so frames can be included.
            # meta.topic is the MQTT topic.
            # Broker comes from env vars.
            topic = meta.topic or "dlstreamer_pipeline_results"
            publish_frame = "true" if meta.publish_frame else "false"
            sink_chains.append(f"mqttsinkpy topic={_format_value(topic)} publish-frame={publish_frame} qos=0")

        elif dest_type == "kafka":
            if not meta.host or not meta.topic:
                raise ValueError(
                    "kafka destination requires destination.metadata.host (host:port) "
                    "and destination.metadata.topic."
                )
            pipeline = _inject_element_property(pipeline, _METAPUBLISH_ELEMENT, "method", "kafka")
            pipeline = _inject_element_property(pipeline, _METAPUBLISH_ELEMENT, "address", meta.host)
            pipeline = _inject_element_property(pipeline, _METAPUBLISH_ELEMENT, "topic", meta.topic)

        elif dest_type == "opcua":
            # OPC-UA node variable; connection from OPCUA_SERVER_* env vars.
            variable = meta.path or "ns=2;s=0"
            sink_chains.append(f"opcuasinkpy variable={variable}")

        elif dest_type in ("influx_write", "influxdb"):
            # InfluxDB bucket from meta.path, measurement from meta.format.
            bucket = meta.path or ""
            measurement = meta.format or "dlstreamer_metadata"
            if not bucket:
                logger.warning(
                    "influx_write destination: no bucket specified (set destination.path)"
                )
            sink_chains.append(f"influxsinkpy bucket={bucket} measurement={measurement}")

        else:
            logger.warning("Unsupported metadata destination type %r — skipping", dest_type)

    # ------------------------------------------------------------------
    # Frame destination(s) — destination.frame may be a single object or a list
    # ------------------------------------------------------------------
    for frame in _as_list(destination.frame):
        frame_type = (frame.type or "").lower()

        if frame_type == "rtsp":
            sink_chains.append(_rtsp_chain(
                frame.path or "stream",
                overlay=frame.overlay,
                overlay_properties=frame.overlay_properties,
                bitrate=frame.encode_bitrate,
                gop_size=frame.encode_gop_size,
            ))

        elif frame_type == "webrtc":
            peer_id = frame.peer_id or frame.path or "dlstreamer"
            sink_chains.append(_webrtc_chain(
                peer_id,
                overlay=frame.overlay,
                overlay_properties=frame.overlay_properties,
                bitrate=frame.bitrate,
            ))

        elif frame_type in ("s3_write", "s3"):
            # S3 bucket from frame.path; connection from S3_STORAGE_* env vars.
            bucket = frame.path or ""
            if not bucket:
                logger.warning(
                    "s3_write destination: no bucket specified (set destination.frame.path)"
                )
            sink_chains.append(f"s3sinkpy bucket={bucket}")

        else:
            logger.warning("Unsupported frame destination type %r — skipping", frame_type)

    if not sink_chains:
        return _release_unconsumed_appsink(pipeline)
    return _replace_appsink_with_chains(pipeline, sink_chains)
