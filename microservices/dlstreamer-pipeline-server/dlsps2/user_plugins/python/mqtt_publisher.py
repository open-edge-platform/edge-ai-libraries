# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""MQTT publisher GStreamer BaseTransform element (``mqttpublisherpy``).

Pass-through replacement for the DLSPS 1.0 ``gvapython`` script
``user_scripts/gvapython/mqtt_publisher/mqtt_publisher.py``. Loaded by the
gst-python plugin loader from ``<GST_PLUGIN_PATH entry>/python/``. Properties,
environment variables, message format and migration steps: see ``README.md``
in this directory.
"""
from __future__ import annotations

import base64
import datetime
import ipaddress
import json
import logging
import os
import re

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GstBase", "1.0")
gi.require_version("GstVideo", "1.0")
from gi.repository import GLib, GObject, Gst, GstBase, GstVideo  # noqa: E402

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import paho.mqtt.client as mqtt  # noqa: E402
from gstgva import VideoFrame  # noqa: E402

Gst.init_python()

logger = logging.getLogger(__name__)

DEFAULT_TOPIC = "dlstreamer_pipeline_results"
JPEG_QUALITY = 85

# format -> (channels, cv2 conversion to BGR or None when already BGR)
_PACKED_FORMATS: dict[str, tuple[int, int | None]] = {
    "BGR": (3, None),
    "RGB": (3, cv2.COLOR_RGB2BGR),
    "BGRA": (4, cv2.COLOR_BGRA2BGR),
    "BGRx": (4, cv2.COLOR_BGRA2BGR),
    "RGBA": (4, cv2.COLOR_RGBA2BGR),
    "RGBx": (4, cv2.COLOR_RGBA2BGR),
    "GRAY8": (1, cv2.COLOR_GRAY2BGR),
}
_YUV_FORMATS = ("NV12", "I420")
SUPPORTED_FORMATS = frozenset(_PACKED_FORMATS) | frozenset(_YUV_FORMATS)

_HOST_LABEL_RE = re.compile(r"(?!-)[A-Za-z0-9-]{1,63}(?<!-)$")


def validate_host(host: str) -> None:
    """Raise ``ValueError`` unless *host* is an IP address or a valid hostname."""
    if not host:
        raise ValueError("MQTT host is empty")
    if ":" in host or all(label.isdigit() for label in host.split(".")):
        try:
            ipaddress.ip_address(host)
        except ValueError as exc:
            raise ValueError(f"Invalid MQTT host IP: {host!r}") from exc
        return
    if len(host) > 253 or not all(_HOST_LABEL_RE.match(label) for label in host.split(".")):
        raise ValueError(f"Invalid MQTT host name: {host!r}")


def parse_port(value: str) -> int:
    """Return *value* as a TCP port, or raise ``ValueError``."""
    port = int(value)
    if not 0 < port < 65536:
        raise ValueError(f"MQTT port out of range: {port}")
    return port


def collect_messages(buf: Gst.Buffer) -> dict:
    """Merge every GVA JSON message attached to *buf* into one dict."""
    metadata: dict = {}
    for raw in VideoFrame(buf).messages():
        try:
            msg = json.loads(raw)
        except ValueError:
            logger.debug("mqttpublisherpy: skipping non-JSON GVA message")
            continue
        if isinstance(msg, dict):
            metadata.update(msg)
    return metadata


def _plane(data: np.ndarray, offset: int, stride: int, rows: int, row_bytes: int) -> np.ndarray:
    """Read-only (rows, row_bytes) view of one image plane, honoring the stride."""
    if rows <= 0 or row_bytes <= 0 or stride < row_bytes:
        raise ValueError("Invalid plane geometry")
    if offset + stride * (rows - 1) + row_bytes > data.size:
        raise ValueError("Buffer is smaller than the frame described by caps")
    return np.lib.stride_tricks.as_strided(
        data[offset:], shape=(rows, row_bytes), strides=(stride, 1), writeable=False
    )


def raw_to_bgr(data: np.ndarray, fmt: str, width: int, height: int,
               strides, offsets) -> np.ndarray:
    """Convert a raw video frame (flat uint8 array) to a BGR image."""
    if fmt in _PACKED_FORMATS:
        channels, code = _PACKED_FORMATS[fmt]
        img = _plane(data, offsets[0], strides[0], height, width * channels)
        img = np.ascontiguousarray(img).reshape(height, width, channels)
        if code is None:
            return img
        return cv2.cvtColor(img, code)

    if fmt in _YUV_FORMATS:
        if width % 2 or height % 2:
            raise ValueError(f"{fmt} frame needs even width and height")
        y = _plane(data, offsets[0], strides[0], height, width)
        if fmt == "NV12":
            uv = _plane(data, offsets[1], strides[1], height // 2, width)
            return cv2.cvtColor(np.vstack((y, uv)), cv2.COLOR_YUV2BGR_NV12)
        u = _plane(data, offsets[1], strides[1], height // 2, width // 2)
        v = _plane(data, offsets[2], strides[2], height // 2, width // 2)
        yuv = np.concatenate((y.ravel(), u.ravel(), v.ravel())).reshape(height * 3 // 2, width)
        return cv2.cvtColor(yuv, cv2.COLOR_YUV2BGR_I420)

    raise ValueError(f"Unsupported frame format: {fmt}")


def encode_jpeg(bgr: np.ndarray, quality: int = JPEG_QUALITY) -> bytes:
    """JPEG-encode a BGR image."""
    ok, encoded = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ValueError("JPEG encoding failed")
    return encoded.tobytes()


def _new_client(protocol: int) -> mqtt.Client:
    if hasattr(mqtt, "CallbackAPIVersion"):  # paho-mqtt >= 2.0
        return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, protocol=protocol)
    return mqtt.Client(protocol=protocol)


class MqttPublisherPy(GstBase.BaseTransform):
    """Pass-through element that publishes GVA metadata (and optionally frames) via MQTT."""

    __gstmetadata__ = (
        "MqttPublisherPy",
        "Filter/Metadata",
        "Publishes GVA metadata (and optionally JPEG frames) to an MQTT broker "
        "and passes buffers through",
        "Intel",
    )
    __gsttemplates__ = (
        Gst.PadTemplate.new("sink", Gst.PadDirection.SINK, Gst.PadPresence.ALWAYS,
                            Gst.Caps.new_any()),
        Gst.PadTemplate.new("src", Gst.PadDirection.SRC, Gst.PadPresence.ALWAYS,
                            Gst.Caps.new_any()),
    )
    __gproperties__ = {
        "topic": (GObject.TYPE_STRING, "MQTT topic", "Topic to publish messages to",
                  DEFAULT_TOPIC, GObject.ParamFlags.READWRITE),
        "publish-frame": (GObject.TYPE_BOOLEAN, "Publish frame",
                          "Add the base64 JPEG-encoded frame to the message",
                          False, GObject.ParamFlags.READWRITE),
        "qos": (GObject.TYPE_INT, "QoS", "MQTT Quality of Service level (0, 1, or 2)",
                0, 2, 0, GObject.ParamFlags.READWRITE),
        "protocol": (GObject.TYPE_INT, "Protocol",
                     "MQTT protocol version: 3 = MQTTv31, 4 = MQTTv311, 5 = MQTTv5",
                     3, 5, 4, GObject.ParamFlags.READWRITE),
        "tls-ca-cert": (GObject.TYPE_STRING, "TLS CA certificate",
                        "CA certificate path; enables TLS when set",
                        "", GObject.ParamFlags.READWRITE),
        "tls-client-cert": (GObject.TYPE_STRING, "TLS client certificate",
                            "Client certificate path", "", GObject.ParamFlags.READWRITE),
        "tls-client-key": (GObject.TYPE_STRING, "TLS client key",
                           "Client private key path", "", GObject.ParamFlags.READWRITE),
    }

    def __init__(self):
        super().__init__()
        self.set_passthrough(True)
        self._props: dict = {
            "topic": DEFAULT_TOPIC,
            "publish-frame": False,
            "qos": 0,
            "protocol": 4,
            "tls-ca-cert": "",
            "tls-client-cert": "",
            "tls-client-key": "",
        }
        self._client: mqtt.Client | None = None
        self._frame_id = 0
        self._add_utctime = False
        self._img_format: str | None = None
        self._video_info: GstVideo.VideoInfo | None = None
        self._disconnected_logged = False
        self._encode_error_logged = False

    def do_get_property(self, prop):
        if prop.name not in self._props:
            raise AttributeError(f"Unknown property: {prop.name}")
        return self._props[prop.name]

    def do_set_property(self, prop, value):
        if prop.name not in self._props:
            raise AttributeError(f"Unknown property: {prop.name}")
        self._props[prop.name] = value

    def _post_error(self, text: str) -> None:
        logger.error("mqttpublisherpy: %s", text)
        err = GLib.Error.new_literal(Gst.ResourceError.quark(), text,
                                     Gst.ResourceError.SETTINGS)
        self.post_message(Gst.Message.new_error(self, err, text))

    def do_start(self) -> bool:
        host = os.environ.get("MQTT_HOST", "")
        try:
            validate_host(host)
            port = parse_port(os.environ.get("MQTT_PORT", "1883"))
        except ValueError as exc:
            self._post_error(f"Invalid MQTT_HOST/MQTT_PORT: {exc}")
            return False

        self._add_utctime = os.environ.get("ADD_UTCTIME_TO_METADATA", "").lower() == "true"
        self._frame_id = 0
        self._disconnected_logged = False

        client = _new_client(self._props["protocol"])
        try:
            if self._props["tls-ca-cert"]:
                client.tls_set(
                    self._props["tls-ca-cert"],
                    self._props["tls-client-cert"] or None,
                    self._props["tls-client-key"] or None,
                )
            client.reconnect_delay_set(min_delay=1, max_delay=30)
            client.on_connect = self._on_connect
            client.on_disconnect = self._on_disconnect
            client.connect_async(host, port)
            client.loop_start()
        except Exception as exc:  # pylint: disable=broad-except
            self._post_error(f"MQTT client setup failed: {exc}")
            return False
        self._client = client
        logger.info("mqttpublisherpy connecting to %s:%d (topic=%s)",
                    host, port, self._props["topic"])
        return True

    def do_stop(self) -> bool:
        if self._client is not None:
            try:
                self._client.disconnect()
                self._client.loop_stop()
            except Exception as exc:  # pylint: disable=broad-except
                logger.debug("mqttpublisherpy disconnect failed: %s", exc)
            self._client = None
        return True

    def _on_connect(self, _client, _userdata, _flags, reason_code, _properties=None):
        logger.info("mqttpublisherpy connected (rc=%s)", reason_code)

    def _on_disconnect(self, *_args):
        logger.info("mqttpublisherpy disconnected")

    def do_set_caps(self, incaps, outcaps):  # pylint: disable=unused-argument
        structure = incaps.get_structure(0)
        self._img_format = structure.get_value("format")
        self._video_info = None
        self._encode_error_logged = False
        if structure.get_name() == "video/x-raw":
            self._video_info = GstVideo.VideoInfo.new_from_caps(incaps)
            if self._props["publish-frame"] and self._img_format not in SUPPORTED_FORMATS:
                logger.warning("mqttpublisherpy: cannot encode %s frames, publishing "
                               "metadata only", self._img_format)
        return True

    def _frame_blob(self, buf: Gst.Buffer) -> str:
        if self._video_info is None:
            return base64.b64encode(buf.extract_dup(0, buf.get_size())).decode("utf-8")
        if self._img_format not in SUPPORTED_FORMATS:
            return ""

        info = self._video_info
        meta = GstVideo.buffer_get_video_meta(buf)
        strides = meta.stride if meta else info.stride
        offsets = meta.offset if meta else info.offset
        ok, mapinfo = buf.map(Gst.MapFlags.READ)
        if not ok:
            raise ValueError("Failed to map buffer")
        try:
            # Encode while mapped: the numpy view does not own the memory.
            data = np.frombuffer(mapinfo.data, dtype=np.uint8)
            jpeg = encode_jpeg(raw_to_bgr(data, self._img_format, info.width, info.height,
                                          strides, offsets))
        finally:
            buf.unmap(mapinfo)
        return base64.b64encode(jpeg).decode("utf-8")

    def do_transform_ip(self, buf: Gst.Buffer) -> Gst.FlowReturn:
        metadata = collect_messages(buf)

        client = self._client
        if client is None or not client.is_connected():
            if not self._disconnected_logged:
                logger.error("mqttpublisherpy: not connected to MQTT broker, dropping messages")
                self._disconnected_logged = True
            return Gst.FlowReturn.OK
        self._disconnected_logged = False

        metadata["frame_id"] = self._frame_id
        if self._add_utctime and "time" not in metadata:
            metadata["time"] = int(datetime.datetime.now(datetime.timezone.utc).timestamp() * 1e9)
        self._frame_id += 1
        metadata["img_format"] = self._img_format

        blob = ""
        if self._props["publish-frame"]:
            try:
                blob = self._frame_blob(buf)
            except Exception as exc:  # pylint: disable=broad-except
                if not self._encode_error_logged:
                    logger.warning("mqttpublisherpy: frame encoding failed: %s", exc)
                    self._encode_error_logged = True

        try:
            client.publish(self._props["topic"],
                           payload=json.dumps({"metadata": metadata, "blob": blob}),
                           qos=self._props["qos"])
        except Exception as exc:  # pylint: disable=broad-except
            logger.error("mqttpublisherpy: publish failed: %s", exc)
        return Gst.FlowReturn.OK


GObject.type_register(MqttPublisherPy)
__gstelementfactory__ = ("mqttpublisherpy", Gst.Rank.NONE, MqttPublisherPy)
