# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for the mqttpublisherpy GStreamer element (user_plugins/python/mqtt_publisher.py).

Pipelines run on real GStreamer; only the paho MQTT client is replaced by a mock.
"""

import base64
import json
import sys
from unittest.mock import MagicMock

import numpy as np
import pytest

# Loaded and registered with real GStreamer by conftest.py, before other modules mock ``gi``.
mp = sys.modules.get("mqtt_publisher")
if mp is None:
    pytest.skip("GStreamer / gstgva not available", allow_module_level=True)

pytestmark = pytest.mark.usefixtures("real_gi")

cv2 = mp.cv2
Gst = mp.Gst
VideoFrame = mp.VideoFrame

# Loading gvametaconvert registers the GVA JSON meta used by VideoFrame.add_message().
Gst.ElementFactory.make("gvametaconvert")

WIDTH, HEIGHT = 64, 48


@pytest.fixture
def client(monkeypatch):
    """Mock paho client returned by the element; records the requested protocol."""
    fake = MagicMock()
    fake.is_connected.return_value = True
    fake.protocols = []

    def factory(protocol):
        fake.protocols.append(protocol)
        return fake

    monkeypatch.setattr(mp, "_new_client", factory)
    monkeypatch.setenv("MQTT_HOST", "broker")
    monkeypatch.setenv("MQTT_PORT", "1883")
    monkeypatch.delenv("ADD_UTCTIME_TO_METADATA", raising=False)
    return fake


def _published(client):
    """Return the (topic, decoded payload, qos) of every publish() call."""
    return [
        (c.args[0], json.loads(c.kwargs["payload"]), c.kwargs["qos"])
        for c in client.publish.call_args_list
    ]


def _wait(pipeline, timeout_s=10):
    msg = pipeline.get_bus().timed_pop_filtered(
        timeout_s * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR
    )
    pipeline.set_state(Gst.State.NULL)
    assert msg is not None, "pipeline timed out"
    return msg


def _run(description):
    """Run a gst-launch description to EOS and return the final bus message."""
    pipeline = Gst.parse_launch(description)
    pipeline.set_state(Gst.State.PLAYING)
    return _wait(pipeline)


def _run_appsrc(caps, buffers, element_props=""):
    """Push *buffers* through ``appsrc ! mqttpublisherpy ! appsink``.

    Returns the final bus message and the bytes of every buffer reaching appsink.
    """
    pipeline = Gst.parse_launch(
        f'appsrc name=src caps="{caps}" format=time ! '
        f"mqttpublisherpy name=pub {element_props} ! "
        "appsink name=sink sync=false emit-signals=true"
    )
    received = []

    def on_sample(sink):
        buf = sink.emit("pull-sample").get_buffer()
        received.append(buf.extract_dup(0, buf.get_size()))
        return Gst.FlowReturn.OK

    pipeline.get_by_name("sink").connect("new-sample", on_sample)
    pipeline.set_state(Gst.State.PLAYING)
    src = pipeline.get_by_name("src")
    for buf in buffers:
        src.emit("push-buffer", buf)
    src.emit("end-of-stream")
    return _wait(pipeline), received


def _buffer(data: bytes, messages=()):
    buf = Gst.Buffer.new_wrapped(data)
    frame = VideoFrame(buf)
    for message in messages:
        frame.add_message(message)
    return buf


def _bgr_test_pattern():
    img = np.zeros((HEIGHT, WIDTH, 3), dtype=np.uint8)
    img[:, :, 0] = 200  # blue
    img[: HEIGHT // 2, :, 2] = 100  # red, top half only
    return img


class TestValidateHost:
    @pytest.mark.parametrize("host", ["mqtt", "broker.local", "my-broker", "10.0.0.1", "::1"])
    def test_valid(self, host):
        mp.validate_host(host)

    @pytest.mark.parametrize(
        "host", ["", "bad_host", "-mqtt", "mqtt-", "1.2.3", "999.1.1.1", "a..b", "x" * 64, "fe80:::1"]
    )
    def test_invalid(self, host):
        with pytest.raises(ValueError):
            mp.validate_host(host)


class TestParsePort:
    def test_valid(self):
        assert mp.parse_port("8883") == 8883

    @pytest.mark.parametrize("value", ["0", "65536", "-1", "abc", ""])
    def test_invalid(self, value):
        with pytest.raises(ValueError):
            mp.parse_port(value)


class TestRawToBgr:
    def test_bgr_returned_unchanged(self):
        img = _bgr_test_pattern()
        out = mp.raw_to_bgr(img.ravel(), "BGR", WIDTH, HEIGHT, [WIDTH * 3], [0])
        np.testing.assert_array_equal(out, img)

    def test_rgb_channels_swapped(self):
        img = _bgr_test_pattern()
        rgb = img[:, :, ::-1].copy()
        out = mp.raw_to_bgr(rgb.ravel(), "RGB", WIDTH, HEIGHT, [WIDTH * 3], [0])
        np.testing.assert_array_equal(out, img)

    @pytest.mark.parametrize("fmt", ["BGRA", "BGRx"])
    def test_four_channel_bgr_drops_alpha(self, fmt):
        img = _bgr_test_pattern()
        bgra = np.dstack((img, np.full((HEIGHT, WIDTH), 7, np.uint8)))
        out = mp.raw_to_bgr(bgra.ravel(), fmt, WIDTH, HEIGHT, [WIDTH * 4], [0])
        np.testing.assert_array_equal(out, img)

    @pytest.mark.parametrize("fmt", ["RGBA", "RGBx"])
    def test_four_channel_rgb_drops_alpha(self, fmt):
        img = _bgr_test_pattern()
        rgba = np.dstack((img[:, :, ::-1], np.full((HEIGHT, WIDTH), 7, np.uint8)))
        out = mp.raw_to_bgr(rgba.ravel(), fmt, WIDTH, HEIGHT, [WIDTH * 4], [0])
        np.testing.assert_array_equal(out, img)

    def test_gray8_expanded_to_three_channels(self):
        gray = np.arange(WIDTH * HEIGHT, dtype=np.uint8).reshape(HEIGHT, WIDTH)
        out = mp.raw_to_bgr(gray.ravel(), "GRAY8", WIDTH, HEIGHT, [WIDTH], [0])
        assert out.shape == (HEIGHT, WIDTH, 3)
        for channel in range(3):
            np.testing.assert_array_equal(out[:, :, channel], gray)

    def test_row_padding_is_skipped(self):
        """Rows padded to a larger stride (e.g. by a decoder) must not leak into the image."""
        width, height, stride = 3, 2, 12
        padded = np.full((height, stride), 255, dtype=np.uint8)
        img = np.arange(width * height * 3, dtype=np.uint8).reshape(height, width * 3)
        padded[:, : width * 3] = img
        out = mp.raw_to_bgr(padded.ravel(), "BGR", width, height, [stride], [0])
        np.testing.assert_array_equal(out, img.reshape(height, width, 3))

    def test_nv12_gray(self):
        y = np.full((HEIGHT, WIDTH), 128, np.uint8)
        uv = np.full((HEIGHT // 2, WIDTH), 128, np.uint8)
        data = np.concatenate((y.ravel(), uv.ravel()))
        out = mp.raw_to_bgr(data, "NV12", WIDTH, HEIGHT, [WIDTH, WIDTH], [0, WIDTH * HEIGHT])
        assert out.shape == (HEIGHT, WIDTH, 3)
        assert np.ptp(out) <= 1  # neutral chroma -> gray

    def test_i420_gray(self):
        y = np.full(WIDTH * HEIGHT, 128, np.uint8)
        chroma = np.full(WIDTH * HEIGHT // 4, 128, np.uint8)
        data = np.concatenate((y, chroma, chroma))
        offsets = [0, WIDTH * HEIGHT, WIDTH * HEIGHT * 5 // 4]
        out = mp.raw_to_bgr(data, "I420", WIDTH, HEIGHT, [WIDTH, WIDTH // 2, WIDTH // 2], offsets)
        assert out.shape == (HEIGHT, WIDTH, 3)
        assert np.ptp(out) <= 1

    def test_unsupported_format(self):
        with pytest.raises(ValueError, match="Unsupported"):
            mp.raw_to_bgr(np.zeros(16, np.uint8), "YUY2", 4, 2, [8], [0])

    def test_buffer_too_small(self):
        with pytest.raises(ValueError, match="smaller"):
            mp.raw_to_bgr(np.zeros(10, np.uint8), "BGR", WIDTH, HEIGHT, [WIDTH * 3], [0])

    def test_stride_smaller_than_row(self):
        with pytest.raises(ValueError, match="geometry"):
            mp.raw_to_bgr(np.zeros(1000, np.uint8), "BGR", 10, 2, [10], [0])

    def test_odd_yuv_size_rejected(self):
        with pytest.raises(ValueError, match="even"):
            mp.raw_to_bgr(np.zeros(1000, np.uint8), "NV12", 5, 4, [5, 5], [0, 20])


def test_encode_jpeg_round_trip():
    img = _bgr_test_pattern()
    jpeg = mp.encode_jpeg(img)
    assert jpeg[:2] == b"\xff\xd8"
    decoded = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    assert decoded.shape == img.shape
    assert np.abs(decoded.astype(int) - img.astype(int)).mean() < 3


class TestCollectMessages:
    def test_messages_merged(self):
        buf = _buffer(b"x", [json.dumps({"objects": [{"id": 1}], "resolution": {"width": 4}}),
                             json.dumps({"tags": {"camera": "a"}})])
        assert mp.collect_messages(buf) == {
            "objects": [{"id": 1}], "resolution": {"width": 4}, "tags": {"camera": "a"}
        }

    def test_non_json_and_non_object_messages_skipped(self):
        buf = _buffer(b"x", ["not json", json.dumps([1, 2]), json.dumps({"ok": True})])
        assert mp.collect_messages(buf) == {"ok": True}

    def test_no_messages(self):
        assert mp.collect_messages(_buffer(b"x")) == {}


def test_new_client_creates_paho_client():
    assert isinstance(mp._new_client(4), mp.mqtt.Client)  # pylint: disable=protected-access


class TestProperties:
    def test_factory_creates_plugin_class(self):
        assert isinstance(Gst.ElementFactory.make("mqttpublisherpy"), mp.MqttPublisherPy)

    def test_defaults(self):
        element = Gst.ElementFactory.make("mqttpublisherpy")
        assert element.get_property("topic") == "dlstreamer_pipeline_results"
        assert element.get_property("publish-frame") is False
        assert element.get_property("qos") == 0
        assert element.get_property("protocol") == 4
        assert element.get_property("tls-ca-cert") == ""

    def test_underscore_names_accepted(self):
        """gvapython kwarg keys (publish_frame) work as-is when injected as properties."""
        pipeline = Gst.parse_launch(
            "fakesrc ! mqttpublisherpy name=pub topic=t publish_frame=true qos=2 protocol=5 ! fakesink"
        )
        element = pipeline.get_by_name("pub")
        assert element.get_property("topic") == "t"
        assert element.get_property("publish-frame") is True
        assert element.get_property("qos") == 2
        assert element.get_property("protocol") == 5


class TestPipeline:
    def test_metadata_published_per_frame(self, client):
        msg = _run(
            f"videotestsrc num-buffers=3 ! video/x-raw,format=BGR,width={WIDTH},height={HEIGHT} ! "
            "mqttpublisherpy topic=results qos=1 ! fakesink"
        )
        assert msg.type == Gst.MessageType.EOS
        published = _published(client)
        assert [p[0] for p in published] == ["results"] * 3
        assert [p[2] for p in published] == [1] * 3
        assert [p[1]["metadata"]["frame_id"] for p in published] == [0, 1, 2]
        assert all(p[1]["metadata"]["img_format"] == "BGR" for p in published)
        assert all(p[1]["blob"] == "" for p in published)
        assert "time" not in published[0][1]["metadata"]
        assert client.protocols == [4]
        client.connect_async.assert_called_once_with("broker", 1883)
        client.loop_start.assert_called_once()
        client.tls_set.assert_not_called()

    def test_client_stopped_on_teardown(self, client):
        _run("videotestsrc num-buffers=1 ! mqttpublisherpy ! fakesink")
        client.disconnect.assert_called_once()
        client.loop_stop.assert_called_once()

    @pytest.mark.parametrize("fmt", ["BGR", "BGRx", "RGB", "GRAY8", "NV12", "I420"])
    def test_frame_published_as_jpeg(self, client, fmt):
        msg = _run(
            f"videotestsrc num-buffers=1 ! video/x-raw,format={fmt},width={WIDTH},height={HEIGHT} ! "
            "mqttpublisherpy publish-frame=true ! fakesink"
        )
        assert msg.type == Gst.MessageType.EOS
        (_, payload, _), = _published(client)
        assert payload["metadata"]["img_format"] == fmt
        jpeg = base64.b64decode(payload["blob"])
        decoded = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        assert decoded.shape == (HEIGHT, WIDTH, 3)

    def test_unsupported_raw_format_publishes_metadata_only(self, client):
        msg = _run(
            f"videotestsrc num-buffers=1 ! video/x-raw,format=YUY2,width={WIDTH},height={HEIGHT} ! "
            "mqttpublisherpy publish-frame=true ! fakesink"
        )
        assert msg.type == Gst.MessageType.EOS
        (_, payload, _), = _published(client)
        assert payload["blob"] == ""
        assert payload["metadata"]["img_format"] == "YUY2"

    def test_encoded_buffer_published_as_is(self, client):
        msg, _ = _run_appsrc("image/jpeg", [_buffer(b"\xff\xd8encoded")], "publish-frame=true")
        assert msg.type == Gst.MessageType.EOS
        (_, payload, _), = _published(client)
        assert base64.b64decode(payload["blob"]) == b"\xff\xd8encoded"
        assert payload["metadata"]["img_format"] is None

    def test_gva_messages_merged_and_buffer_passed_through(self, client):
        caps = f"video/x-raw,format=GRAY8,width={WIDTH},height={HEIGHT},framerate=30/1"
        data = bytes(range(256)) * (WIDTH * HEIGHT // 256)
        meta = json.dumps({"objects": [{"detection": {"label": "box"}}], "frame_id": 99})
        msg, received = _run_appsrc(caps, [_buffer(data, [meta])])
        assert msg.type == Gst.MessageType.EOS
        assert received == [data]
        (_, payload, _), = _published(client)
        assert payload["metadata"]["objects"] == [{"detection": {"label": "box"}}]
        assert payload["metadata"]["frame_id"] == 0  # element's counter wins, as in gvapython

    def test_gvametaconvert_output_published(self, client):
        _run(
            f"videotestsrc num-buffers=1 ! video/x-raw,format=BGR,width={WIDTH},height={HEIGHT} ! "
            "gvametaconvert add-empty-results=true ! mqttpublisherpy ! fakesink"
        )
        (_, payload, _), = _published(client)
        assert payload["metadata"]["resolution"] == {"width": WIDTH, "height": HEIGHT}
        assert payload["metadata"]["frame_id"] == 0

    def test_utc_time_added(self, client, monkeypatch):
        monkeypatch.setenv("ADD_UTCTIME_TO_METADATA", "TRUE")
        _run("videotestsrc num-buffers=1 ! mqttpublisherpy ! fakesink")
        (_, payload, _), = _published(client)
        assert isinstance(payload["metadata"]["time"], int)
        assert payload["metadata"]["time"] > 1_600_000_000 * 10**9

    def test_existing_time_kept(self, client, monkeypatch):
        monkeypatch.setenv("ADD_UTCTIME_TO_METADATA", "true")
        caps = f"video/x-raw,format=GRAY8,width={WIDTH},height={HEIGHT},framerate=30/1"
        buf = _buffer(bytes(WIDTH * HEIGHT), [json.dumps({"time": 42})])
        _run_appsrc(caps, [buf])
        (_, payload, _), = _published(client)
        assert payload["metadata"]["time"] == 42

    def test_not_connected_drops_messages_but_passes_buffers(self, client):
        client.is_connected.return_value = False
        caps = f"video/x-raw,format=GRAY8,width={WIDTH},height={HEIGHT},framerate=30/1"
        bufs = [_buffer(bytes(WIDTH * HEIGHT)) for _ in range(2)]
        msg, received = _run_appsrc(caps, bufs)
        assert msg.type == Gst.MessageType.EOS
        assert len(received) == 2
        client.publish.assert_not_called()

    def test_frame_id_counts_published_frames_only(self, client):
        client.is_connected.side_effect = [False, True, True]
        caps = f"video/x-raw,format=GRAY8,width={WIDTH},height={HEIGHT},framerate=30/1"
        _run_appsrc(caps, [_buffer(bytes(WIDTH * HEIGHT)) for _ in range(3)])
        assert [p[1]["metadata"]["frame_id"] for p in _published(client)] == [0, 1]

    def test_publish_error_does_not_stop_pipeline(self, client):
        client.publish.side_effect = RuntimeError("broker gone")
        msg = _run("videotestsrc num-buffers=2 ! mqttpublisherpy ! fakesink")
        assert msg.type == Gst.MessageType.EOS
        assert client.publish.call_count == 2

    def test_tls_and_protocol(self, client):
        _run(
            "videotestsrc num-buffers=1 ! mqttpublisherpy protocol=5 tls-ca-cert=/certs/ca.crt "
            "tls-client-cert=/certs/client.crt tls-client-key=/certs/client.key ! fakesink"
        )
        assert client.protocols == [5]
        client.tls_set.assert_called_once_with("/certs/ca.crt", "/certs/client.crt", "/certs/client.key")

    def test_tls_ca_only(self, client):
        _run("videotestsrc num-buffers=1 ! mqttpublisherpy tls-ca-cert=/certs/ca.crt ! fakesink")
        client.tls_set.assert_called_once_with("/certs/ca.crt", None, None)

    def test_client_setup_failure_is_pipeline_error(self, client):
        client.tls_set.side_effect = FileNotFoundError("ca.crt")
        msg = _run("videotestsrc num-buffers=1 ! mqttpublisherpy tls-ca-cert=/missing ! fakesink")
        assert msg.type == Gst.MessageType.ERROR
        assert "MQTT client setup failed" in msg.parse_error()[0].message


class TestStartValidation:
    @pytest.mark.parametrize(
        "host, port",
        [(None, "1883"), ("", "1883"), ("bad host", "1883"), ("broker", "notaport"), ("broker", "70000")],
    )
    def test_invalid_broker_settings_fail_pipeline(self, client, monkeypatch, host, port):
        if host is None:
            monkeypatch.delenv("MQTT_HOST")
        else:
            monkeypatch.setenv("MQTT_HOST", host)
        monkeypatch.setenv("MQTT_PORT", port)
        msg = _run("videotestsrc num-buffers=1 ! mqttpublisherpy ! fakesink")
        assert msg.type == Gst.MessageType.ERROR
        assert "MQTT_HOST/MQTT_PORT" in msg.parse_error()[0].message
        client.connect_async.assert_not_called()

    def test_default_port(self, client, monkeypatch):
        monkeypatch.delenv("MQTT_PORT")
        _run("videotestsrc num-buffers=1 ! mqttpublisherpy ! fakesink")
        client.connect_async.assert_called_once_with("broker", 1883)
