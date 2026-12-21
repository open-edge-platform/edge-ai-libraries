# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Full DLStreamer pipeline: decode -> gvadetect -> gvametaconvert -> gvametapublish.

Uses the dlsps 1.0 sample model and video mounted at /home/pipeline-server/resources.
"""

import base64
import importlib
import json
import logging
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import threading
import time
import uuid

import pytest

from .conftest import SHORT_PIPELINE, wait_for

RESOURCES = "/home/pipeline-server/resources"
VIDEO = f"{RESOURCES}/videos/warehouse.avi"
VIDEO_FRAMES = 2916
VIDEO_FPS = 30
VIDEO_RESOLUTION = {"width": 640, "height": 480}
MODEL = f"{RESOURCES}/models/geti/pallet_defect_detection/deployment/Detection/model/model.xml"
MODEL_LABELS = {"box", "shipping_label", "defect"}
MAX_FRAMES = 300
# Frames of the mqttpublisherpy tests, which publish for every frame.
PUBLISHER_FRAMES = 50
COMPLETION_TIMEOUT = 120.0

GT_PATH = pathlib.Path(__file__).parent / "groundtruth" / "pallet_defect_detection_warehouse_cpu.jsonl"
# Frames past MAX_FRAMES vary between runs, so the groundtruth covers only the first MAX_FRAMES.
GT_WINDOW_NS = MAX_FRAMES * 10**9 // VIDEO_FPS
UPDATE_GT = bool(os.environ.get("DLSPS_UPDATE_GT"))
# Checkout of https://github.com/open-edge-platform/dl-streamer-tests, which provides the comparator.
DLSTREAMER_TESTS_DIR = pathlib.Path(
    os.environ.get("DLSTREAMER_TESTS_DIR", pathlib.Path(__file__).parents[2] / "dl-streamer-tests"))

SERVER_CONTAINER = os.environ.get("DLSPS_CONTAINER", "dlsps2-pipeline-server")
# Broker as reached from the tests and from the server; both are the compose `broker` service.
MQTT_HOST = os.environ.get("DLSPS_MQTT_HOST", "localhost")
MQTT_PORT = int(os.environ.get("DLSPS_MQTT_PORT", "1883"))
MQTT_ADDRESS = os.environ.get("DLSPS_MQTT_ADDRESS", "mqtt:1883")


def detection_pipeline(publish, max_frames=MAX_FRAMES):
    # identity eos-after is not exact: frames already queued in the decoder are still pushed after EOS.
    return (
        f"filesrc location={VIDEO} ! decodebin3 ! identity eos-after={max_frames} ! videoconvert ! "
        f"gvadetect model={MODEL} device=CPU ! gvametaconvert ! gvametapublish {publish} ! fakesink"
    )


def run_to_completion(start_pipeline, pipeline_status, pipeline, max_frames=MAX_FRAMES, **options):
    instance_id = start_pipeline(pipeline, **options)
    status = wait_for(
        lambda: pipeline_status(instance_id),
        lambda s: s["state"] in ("COMPLETED", "ERROR"),
        timeout=COMPLETION_TIMEOUT,
    )
    assert status["state"] == "COMPLETED", status["message"]
    assert max_frames <= status["frame_count"] < VIDEO_FRAMES
    return status


def check_metadata(frames, frame_count):
    """Without add-empty-results only frames with detections are published."""
    assert 0 < len(frames) <= frame_count
    timestamps = [frame["timestamp"] for frame in frames]
    assert timestamps == sorted(set(timestamps))
    for frame in frames:
        assert frame["resolution"] == VIDEO_RESOLUTION
        assert frame["objects"]
        for obj in frame["objects"]:
            detection = obj["detection"]
            assert detection["label"] in MODEL_LABELS
            assert 0 < detection["confidence"] <= 1
            box = detection["bounding_box"]
            assert 0 <= box["x_min"] < box["x_max"] <= 1
            assert 0 <= box["y_min"] < box["y_max"] <= 1


@pytest.fixture
def server_file():
    """Path in the server container and a reader for it; removed on teardown."""
    docker = shutil.which("docker")
    if docker is None:
        pytest.skip("docker CLI is needed to read files from the server container")
    path = f"/tmp/dlsps2-functional-{uuid.uuid4()}.jsonl"

    def _read():
        # docker cp cannot read the container's /tmp, which is a tmpfs mount.
        return subprocess.run([docker, "exec", SERVER_CONTAINER, "cat", path],
                              check=True, capture_output=True, text=True, timeout=30).stdout

    yield path, _read
    subprocess.run([docker, "exec", SERVER_CONTAINER, "rm", "-f", path],
                   check=False, capture_output=True, timeout=30)


@pytest.fixture
def mqtt_topic():
    """Fresh topic subscribed on the broker; returns the topic and the list of received payloads."""
    mqtt = pytest.importorskip("paho.mqtt.client")
    topic = f"dlsps2/functional/{uuid.uuid4()}"
    received = []
    subscribed = threading.Event()
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.on_connect = lambda c, *_: c.subscribe(topic, qos=1)
    client.on_subscribe = lambda *_: subscribed.set()
    client.on_message = lambda _c, _u, message: received.append(message.payload)
    client.connect(MQTT_HOST, MQTT_PORT)
    client.loop_start()
    try:
        assert subscribed.wait(10), f"could not subscribe to {topic} on {MQTT_HOST}:{MQTT_PORT}"
        yield topic, received
    finally:
        client.loop_stop()
        client.disconnect()


def wait_until_stable(read, interval=1.0, timeout=10.0):
    """Return read() once two reads in a row are equal."""
    deadline = time.monotonic() + timeout
    last = read()
    while time.monotonic() < deadline:
        time.sleep(interval)
        current = read()
        if current == last:
            break
        last = current
    return last


def publisher_pipeline(topic, publish_frame):
    # Unlike gvametapublish, mqttpublisherpy publishes a message for every frame, also without detections.
    return (
        f"filesrc location={VIDEO} ! decodebin3 ! identity eos-after={PUBLISHER_FRAMES} ! videoconvert ! "
        f"gvadetect model={MODEL} device=CPU ! gvametaconvert ! "
        f"mqttpublisherpy topic={topic} publish-frame={str(publish_frame).lower()} ! fakesink"
    )


def jpeg_size(data):
    """(width, height) from the first start-of-frame marker of a JPEG."""
    assert data[:2] == b"\xff\xd8", "not a JPEG"
    pos = 2
    while pos + 4 <= len(data):
        marker = data[pos + 1]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack(">HH", data[pos + 5:pos + 9])
            return width, height
        pos += 2 + struct.unpack(">H", data[pos + 2:pos + 4])[0]
    raise AssertionError("no start-of-frame marker in JPEG")


def run_publisher_pipeline(start_pipeline, pipeline_status, pipeline):
    # Validation prerolls the pipeline and would publish the first frames a second time.
    return run_to_completion(start_pipeline, pipeline_status, pipeline, PUBLISHER_FRAMES,
                             validate_pipeline=False)


def check_publisher_messages(messages, frame_count):
    """Envelope and fields added by mqttpublisherpy, and the metadata of the frames with detections."""
    assert PUBLISHER_FRAMES <= len(messages) <= frame_count
    for message in messages:
        assert set(message) == {"metadata", "blob"}
    metadata = [message["metadata"] for message in messages]
    assert [m["frame_id"] for m in metadata] == list(range(len(messages)))
    assert {m["img_format"] for m in metadata} == {metadata[0]["img_format"]}
    assert metadata[0]["img_format"]
    check_metadata([m for m in metadata if "objects" in m], frame_count)


def test_detection_pipeline_completes(start_pipeline, pipeline_status):
    status = run_to_completion(start_pipeline, pipeline_status, detection_pipeline("method=file file-path=/dev/null"))
    assert status["avg_fps"] > 0
    assert status["stop_time"] is not None


def test_detection_metadata_published_to_file(start_pipeline, pipeline_status, server_file):
    path, read = server_file
    pipeline = detection_pipeline(f"method=file file-path={path} file-format=json-lines")
    status = run_to_completion(start_pipeline, pipeline_status, pipeline)
    frames = [json.loads(line) for line in read().splitlines() if line.strip()]
    check_metadata(frames, status["frame_count"])


def test_detection_metadata_published_to_mqtt(start_pipeline, pipeline_status, mqtt_topic):
    topic, received = mqtt_topic
    pipeline = detection_pipeline(f"method=mqtt address={MQTT_ADDRESS} topic={topic}")
    status = run_to_completion(start_pipeline, pipeline_status, pipeline)
    wait_until_stable(lambda: len(received))
    check_metadata([json.loads(payload) for payload in received], status["frame_count"])


def test_mqtt_publisher_element_publishes_metadata(start_pipeline, pipeline_status, mqtt_topic):
    topic, received = mqtt_topic
    status = run_publisher_pipeline(start_pipeline, pipeline_status, publisher_pipeline(topic, False))
    wait_until_stable(lambda: len(received))
    messages = [json.loads(payload) for payload in received]
    check_publisher_messages(messages, status["frame_count"])
    assert all(message["blob"] == "" for message in messages)


def test_mqtt_publisher_element_publishes_frames(start_pipeline, pipeline_status, mqtt_topic):
    topic, received = mqtt_topic
    status = run_publisher_pipeline(start_pipeline, pipeline_status, publisher_pipeline(topic, True))
    wait_until_stable(lambda: len(received))
    messages = [json.loads(payload) for payload in received]
    check_publisher_messages(messages, status["frame_count"])
    for message in messages:
        assert (jpeg_size(base64.b64decode(message["blob"], validate=True))
                == (VIDEO_RESOLUTION["width"], VIDEO_RESOLUTION["height"]))


def test_stopping_detection_pipeline_keeps_metadata_valid(client, start_pipeline, pipeline_status, server_file):
    path, read = server_file
    pipeline = detection_pipeline(f"method=file file-path={path} file-format=json-lines", max_frames=VIDEO_FRAMES)
    instance_id = start_pipeline(pipeline)
    running = wait_for(lambda: pipeline_status(instance_id),
                       lambda s: s["frame_count"] >= 60 or s["state"] in ("COMPLETED", "ERROR", "ABORTED"),
                       timeout=COMPLETION_TIMEOUT)
    assert running["state"] == "RUNNING", running["message"]

    assert client.delete(f"/pipelines/{instance_id}").status_code == 200
    status = wait_for(lambda: pipeline_status(instance_id), lambda s: s["state"] == "ABORTED")
    assert status["state"] == "ABORTED"
    assert status["frame_count"] < VIDEO_FRAMES
    # Every line must be complete JSON; frames in flight at the stop may be published but not counted.
    check_metadata([json.loads(line) for line in read().splitlines() if line.strip()], VIDEO_FRAMES)

    # The worker that ran the stopped pipeline still runs new ones.
    next_id = start_pipeline(SHORT_PIPELINE)
    assert wait_for(lambda: pipeline_status(next_id), lambda s: s["state"] in ("COMPLETED", "ERROR"))["state"] == "COMPLETED"


@pytest.fixture
def compare_with_groundtruth(tmp_path):
    """Compare JSON lines with GT_PATH using VideoGTComparator from dl-streamer-tests."""

    def _compare(lines):
        functional_tests = DLSTREAMER_TESTS_DIR / "functional_tests"
        if not (functional_tests / "gt_compare" / "gt_comparators").is_dir():
            pytest.skip(f"dl-streamer-tests not found at {DLSTREAMER_TESTS_DIR}; set DLSTREAMER_TESTS_DIR")
        for path in (functional_tests, functional_tests / "gt_compare"):
            if str(path) not in sys.path:
                sys.path.insert(0, str(path))
        vgc = pytest.importorskip("gt_comparators.video_gt_comparator")
        base = importlib.import_module("base_gt_comparator")
        keys = importlib.import_module("pipeline_test.regression_test.config_keys")

        prediction = tmp_path / "prediction.json"
        case = base.RuntimeTestCase(
            input={
                keys.GT_BASE_FOLDER_FIELD: str(GT_PATH.parent),
                keys.GT_FILE_NAME_FIELD: GT_PATH.name,
                keys.TEST_TYPE: base.TestType.pipeline,
                # The comparator takes the prediction path from file-path of gvametapublish.
                keys.PIPELINE_CMD_FIELD: f"fakesrc ! gvametapublish file-path={prediction} ! fakesink",
            },
            name="dlsps2_detection",
            result=base.CaseResult(logging.getLogger(__name__)),
        )
        # Defaults of the dl-streamer-tests regression_test runner.
        config = vgc.VGTComparatorConfig(
            vgc.ObjectDetComparatorConfig(prob_thr=0, abs_thr=8e-2, rel_thr=8e-2, iou_thr=0.9,
                                          error_thr=0.03, low_conf_thr=0.55),
            vgc.CheckLevel.full,
        )
        comparator = vgc.VideoGTComparator(case, config, edistance_th=0.01, lbl_max_err_thr=0.05)
        # Written after the comparator is created, which deletes an existing prediction file.
        prediction.write_text("\n".join(lines) + "\n", encoding="utf-8")
        try:
            comparator.compare()
        except vgc.GTComparisionError as err:
            pytest.fail(f"{err}\n{case.result.test_error}")

    return _compare


def test_detection_metadata_matches_groundtruth(start_pipeline, pipeline_status, server_file,
                                                compare_with_groundtruth):
    path, read = server_file
    pipeline = detection_pipeline(f"method=file file-path={path} file-format=json-lines")
    run_to_completion(start_pipeline, pipeline_status, pipeline)
    lines = [line for line in read().splitlines()
             if line.strip() and json.loads(line)["timestamp"] < GT_WINDOW_NS]
    if UPDATE_GT:
        GT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
        pytest.skip(f"groundtruth written to {GT_PATH}")
    assert GT_PATH.is_file(), f"{GT_PATH} is missing; create it with DLSPS_UPDATE_GT=1"
    compare_with_groundtruth(lines)
