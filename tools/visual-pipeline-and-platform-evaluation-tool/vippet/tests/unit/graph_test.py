# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import re
import os
import unittest
from dataclasses import dataclass
from typing import Optional
from unittest.mock import MagicMock, patch

from graph import (
    Edge,
    Graph,
    InputKind,
    Node,
    OUTPUT_PLACEHOLDER,
)
from video_encoder import ENCODER_DEVICE_CPU, ENCODER_DEVICE_GPU

# Pipelines run on DLSPS 2.0, which these tests do not reach: decoder and
# encoder selection sees no server elements instead of asking the server.
_elements_patcher = patch("explore.GstInspector._get_gst_elements", return_value=[])


def setUpModule() -> None:
    """Install the element-list patch before any test runs."""
    _elements_patcher.start()


def tearDownModule() -> None:
    """Remove the element-list patch after the module's tests finish."""
    _elements_patcher.stop()


class TestGraphCpuPinning(unittest.TestCase):
    def test_pinning_round_trips_and_reaches_simple_view(self):
        graph = Graph.from_dict({"nodes": [], "edges": [], "cpu_pinning": [13, 12, 13]})
        self.assertEqual(graph.cpu_pinning, [12, 13])
        self.assertEqual(Graph.from_dict(graph.to_dict()).cpu_pinning, [12, 13])
        self.assertEqual(graph.to_simple_view().cpu_pinning, [12, 13])

    def test_invalid_cpu_pinning_is_rejected(self):
        for cpus in ([-1], [True], ["12"], [1.5], "12", None):
            with self.subTest(cpus=cpus), self.assertRaises(ValueError):
                Graph.from_dict({"nodes": [], "edges": [], "cpu_pinning": cpus})


class TestGraphVdboxDecode(unittest.TestCase):
    @staticmethod
    def _media_graph(source: Node, cpu_pinning: list[int]) -> Graph:
        return Graph(
            nodes=[
                source,
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
            cpu_pinning=cpu_pinning,
        )

    def test_pinned_compressed_input_uses_vdbox(self):
        source = Node(id="0", type="filesrc", data={"location": "a.mp4"})
        for codec in ("h265", None):
            with (
                self.subTest(codec=codec),
                patch.object(Graph, "determine_input_codec", return_value=codec),
            ):
                self.assertTrue(self._media_graph(source, [12]).uses_vdbox_decode())
                self.assertFalse(self._media_graph(source, []).uses_vdbox_decode())

    def test_raw_bayer_and_image_set_inputs_skip_vdbox(self):
        cases = {
            "raw": (Node(id="0", type="v4l2src", data={}), "YUYV"),
            "bayer": (Node(id="0", type="aravissrc", data={}), "BayerRG8"),
            "image_set": (
                Node(id="0", type="multifilesrc", data={"__image_set": "jpg"}),
                "jpg",
            ),
        }
        for name, (source, codec) in cases.items():
            with (
                self.subTest(name),
                patch.object(Graph, "determine_input_codec", return_value=codec),
            ):
                self.assertFalse(self._media_graph(source, [12]).uses_vdbox_decode())


# Create mock instances for SupportedModelsManager and VideosManager
mock_models_manager_instance = MagicMock()
mock_videos_manager_instance = MagicMock()


def _mock_get_video_filename(path: str) -> str:
    return os.path.basename(path)


def _mock_get_video_path(filename: str) -> str:
    return os.path.join("/tmp", filename)


def _mock_find_model_by_model_and_proc_path(
    model_path: str,
    model_proc_path: Optional[str] = None,
    installed_only: bool = True,
):
    del installed_only  # tolerated for parity with the real signature
    mapped_names = [
        "yolov8_license_plate_detector",
        "ch_PP-OCRv4_rec_infer",
        "${MODEL_YOLOv5s_416}+PROC",
        "${MODEL_RESNET}+PROC",
        "${MODEL_YOLOv11n}+PROC",
        "${MODEL_RESNET}+PROC",
        "${MODEL_YOLOv5m}+PROC",
        "${MODEL_RESNET}+PROC",
        "${MODEL_MOBILENET}+PROC",
        "${MODEL_YOLOv11n}+PROC",
        "${MODEL_RESNET}+PROC",
        "${MODEL_MOBILENET}+PROC",
        "${LPR_MODEL}",
        "${OCR_MODEL}",
        "${YOLO11n_POST_MODEL}",
    ]

    base_name = os.path.splitext(os.path.basename(model_path))[0]

    if base_name in mapped_names:
        mock_model = MagicMock()
        mock_model.display_name = base_name
        return mock_model
    else:
        return None


def _mock_find_model_by_display_name(name: str):
    mock_model = MagicMock()

    if name.startswith("${"):
        mock_model.model_path_full = os.path.join("/models", name)
    else:
        mock_model.model_path_full = os.path.join("/models", f"{name}.xml")

    if name.endswith("+PROC"):
        mock_model.model_proc_full = os.path.join(
            "/models/proc", name.removesuffix("+PROC")
        )
    else:
        mock_model.model_proc_full = ""

    return mock_model


mock_models_manager_instance.find_model_by_model_and_proc_path.side_effect = (
    _mock_find_model_by_model_and_proc_path
)
mock_models_manager_instance.find_installed_model_by_display_name.side_effect = (
    _mock_find_model_by_display_name
)
mock_videos_manager_instance.get_video_filename.side_effect = _mock_get_video_filename
mock_videos_manager_instance.get_video_path.side_effect = _mock_get_video_path


@dataclass
class ParseTestCase:
    pipeline_description: str
    pipeline_graph: Graph
    pipeline_graph_simple: Graph


parse_test_cases = [
    # old simplevs
    ParseTestCase(
        r"filesrc location=/tmp/license-plate-detection.mp4 ! decodebin3 ! vapostproc ! "
        r"video/x-raw(memory:VAMemory) ! gvafpscounter starting-frame=500 ! "
        r"gvadetect model=/models/yolov8_license_plate_detector.xml model-instance-id=detect0 device=GPU "
        r"pre-process-backend=va-surface-sharing batch-size=0 inference-interval=3 nireq=0 ! queue ! "
        r"gvatrack tracking-type=short-term-imageless ! queue ! "
        r"gvaclassify model=/models/ch_PP-OCRv4_rec_infer.xml "
        r"model-instance-id=classify0 device=GPU pre-process-backend=va-surface-sharing batch-size=0 "
        r"inference-interval=3 nireq=0 reclassify-interval=1 ! queue ! gvawatermark ! "
        r"gvametaconvert format=json json-indent=4 source=/dev/null ! "
        r"gvametapublish method=file file-path=/dev/null ! vah264enc ! h264parse ! mp4mux ! "
        r"filesink location=/tmp/license-plate-detection-output.mp4",
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="filesrc",
                    data={"location": "license-plate-detection.mp4"},
                ),
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="vapostproc", data={}),
                Node(id="3", type="video/x-raw(memory:VAMemory)", data={}),
                Node(id="4", type="gvafpscounter", data={"starting-frame": "500"}),
                Node(
                    id="5",
                    type="gvadetect",
                    data={
                        "model": "yolov8_license_plate_detector",
                        "model-instance-id": "detect0",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "batch-size": "0",
                        "inference-interval": "3",
                        "nireq": "0",
                    },
                ),
                Node(id="6", type="queue", data={}),
                Node(
                    id="7",
                    type="gvatrack",
                    data={"tracking-type": "short-term-imageless"},
                ),
                Node(id="8", type="queue", data={}),
                Node(
                    id="9",
                    type="gvaclassify",
                    data={
                        "model": "ch_PP-OCRv4_rec_infer",
                        "model-instance-id": "classify0",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "batch-size": "0",
                        "inference-interval": "3",
                        "nireq": "0",
                        "reclassify-interval": "1",
                    },
                ),
                Node(id="10", type="queue", data={}),
                Node(id="11", type="gvawatermark", data={}),
                Node(
                    id="12",
                    type="gvametaconvert",
                    data={
                        "format": "json",
                        "json-indent": "4",
                        "source": "/dev/null",
                    },
                ),
                Node(
                    id="13",
                    type="gvametapublish",
                    data={"method": "file", "file-path": "/dev/null"},
                ),
                Node(id="14", type="vah264enc", data={}),
                Node(id="15", type="h264parse", data={}),
                Node(id="16", type="mp4mux", data={}),
                Node(
                    id="17",
                    type="filesink",
                    data={"location": "/tmp/license-plate-detection-output.mp4"},
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="5", target="6"),
                Edge(id="6", source="6", target="7"),
                Edge(id="7", source="7", target="8"),
                Edge(id="8", source="8", target="9"),
                Edge(id="9", source="9", target="10"),
                Edge(id="10", source="10", target="11"),
                Edge(id="11", source="11", target="12"),
                Edge(id="12", source="12", target="13"),
                Edge(id="13", source="13", target="14"),
                Edge(id="14", source="14", target="15"),
                Edge(id="15", source="15", target="16"),
                Edge(id="16", source="16", target="17"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={
                        "kind": InputKind.VIDEO,
                        "source": "license-plate-detection.mp4",
                    },
                ),
                Node(id="4", type="gvafpscounter", data={"starting-frame": "500"}),
                Node(
                    id="5",
                    type="gvadetect",
                    data={
                        "model": "yolov8_license_plate_detector",
                        "model-instance-id": "detect0",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "batch-size": "0",
                        "inference-interval": "3",
                        "nireq": "0",
                    },
                ),
                Node(
                    id="7",
                    type="gvatrack",
                    data={"tracking-type": "short-term-imageless"},
                ),
                Node(
                    id="9",
                    type="gvaclassify",
                    data={
                        "model": "ch_PP-OCRv4_rec_infer",
                        "model-instance-id": "classify0",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "batch-size": "0",
                        "inference-interval": "3",
                        "nireq": "0",
                        "reclassify-interval": "1",
                    },
                ),
                Node(id="11", type="gvawatermark", data={}),
                Node(
                    id="12",
                    type="gvametaconvert",
                    data={
                        "format": "json",
                        "json-indent": "4",
                        "source": "/dev/null",
                    },
                ),
                Node(
                    id="13",
                    type="gvametapublish",
                    data={"method": "file", "file-path": "/dev/null"},
                ),
                Node(
                    id="17",
                    type="filesink",
                    data={"location": "/tmp/license-plate-detection-output.mp4"},
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="4"),
                Edge(id="1", source="4", target="5"),
                Edge(id="2", source="5", target="7"),
                Edge(id="3", source="7", target="9"),
                Edge(id="4", source="9", target="11"),
                Edge(id="5", source="11", target="12"),
                Edge(id="6", source="12", target="13"),
                Edge(id="7", source="13", target="17"),
            ],
        ),
    ),
    # gst docs tee example
    ParseTestCase(
        r"filesrc location=/tmp/song.ogg ! decodebin ! tee name=t ! queue ! audioconvert ! audioresample "
        r"! autoaudiosink t. ! queue ! audioconvert ! goom ! videoconvert ! autovideosink",
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="filesrc",
                    data={"location": "song.ogg"},
                ),
                Node(id="1", type="decodebin", data={}),
                Node(id="2", type="tee", data={"name": "t"}),
                Node(id="3", type="queue", data={}),
                Node(id="4", type="audioconvert", data={}),
                Node(id="5", type="audioresample", data={}),
                Node(id="6", type="autoaudiosink", data={}),
                Node(id="7", type="queue", data={}),
                Node(id="8", type="audioconvert", data={}),
                Node(id="9", type="goom", data={}),
                Node(id="10", type="videoconvert", data={}),
                Node(id="11", type="autovideosink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="5", target="6"),
                Edge(id="6", source="2", target="7"),
                Edge(id="7", source="7", target="8"),
                Edge(id="8", source="8", target="9"),
                Edge(id="9", source="9", target="10"),
                Edge(id="10", source="10", target="11"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "song.ogg"},
                ),
                Node(id="6", type="autoaudiosink", data={}),
                Node(id="11", type="autovideosink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="6"),
                Edge(id="1", source="0", target="11"),
            ],
        ),
    ),
    # 2 nested tees
    ParseTestCase(
        r"filesrc location=/tmp/song.ogg ! decodebin ! tee name=t ! queue ! audioconvert ! tee name=x ! "
        r"queue ! audiorate ! autoaudiosink x. ! queue ! audioresample ! autoaudiosink t. ! queue "
        r"! audioconvert ! goom ! videoconvert ! autovideosink",
        Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "song.ogg"}),
                Node(id="1", type="decodebin", data={}),
                Node(id="2", type="tee", data={"name": "t"}),
                Node(id="3", type="queue", data={}),
                Node(id="4", type="audioconvert", data={}),
                Node(id="5", type="tee", data={"name": "x"}),
                Node(id="6", type="queue", data={}),
                Node(id="7", type="audiorate", data={}),
                Node(id="8", type="autoaudiosink", data={}),
                Node(id="9", type="queue", data={}),
                Node(id="10", type="audioresample", data={}),
                Node(id="11", type="autoaudiosink", data={}),
                Node(id="12", type="queue", data={}),
                Node(id="13", type="audioconvert", data={}),
                Node(id="14", type="goom", data={}),
                Node(id="15", type="videoconvert", data={}),
                Node(id="16", type="autovideosink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="5", target="6"),
                Edge(id="6", source="6", target="7"),
                Edge(id="7", source="7", target="8"),
                Edge(id="8", source="5", target="9"),
                Edge(id="9", source="9", target="10"),
                Edge(id="10", source="10", target="11"),
                Edge(id="11", source="2", target="12"),
                Edge(id="12", source="12", target="13"),
                Edge(id="13", source="13", target="14"),
                Edge(id="14", source="14", target="15"),
                Edge(id="15", source="15", target="16"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "song.ogg"},
                ),
                Node(id="8", type="autoaudiosink", data={}),
                Node(id="11", type="autoaudiosink", data={}),
                Node(id="16", type="autovideosink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="8"),
                Edge(id="1", source="0", target="11"),
                Edge(id="2", source="0", target="16"),
            ],
        ),
    ),
    # template
    ParseTestCase(
        r"filesrc location=/tmp/XXX ! demux ! tee name=t ! queue ! splitmuxsink location=/tmp/output_%02d.mp4 "
        r"t. ! queue ! h264parse ! vah264dec ! "
        r"gvadetect ! queue ! gvatrack ! gvaclassify ! queue ! "
        r"gvawatermark ! gvafpscounter ! gvametaconvert ! gvametapublish ! "
        r"vah264enc ! h264parse ! mp4mux ! filesink location=/tmp/YYY",
        Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "XXX"}),
                Node(id="1", type="demux", data={}),
                Node(id="2", type="tee", data={"name": "t"}),
                Node(id="3", type="queue", data={}),
                Node(
                    id="4",
                    type="splitmuxsink",
                    data={"location": "/tmp/output_%02d.mp4"},
                ),
                Node(id="5", type="queue", data={}),
                Node(id="6", type="h264parse", data={}),
                Node(id="7", type="vah264dec", data={}),
                Node(id="8", type="gvadetect", data={}),
                Node(id="9", type="queue", data={}),
                Node(id="10", type="gvatrack", data={}),
                Node(id="11", type="gvaclassify", data={}),
                Node(id="12", type="queue", data={}),
                Node(id="13", type="gvawatermark", data={}),
                Node(id="14", type="gvafpscounter", data={}),
                Node(id="15", type="gvametaconvert", data={}),
                Node(id="16", type="gvametapublish", data={}),
                Node(id="17", type="vah264enc", data={}),
                Node(id="18", type="h264parse", data={}),
                Node(id="19", type="mp4mux", data={}),
                Node(id="20", type="filesink", data={"location": "/tmp/YYY"}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="2", target="5"),
                Edge(id="5", source="5", target="6"),
                Edge(id="6", source="6", target="7"),
                Edge(id="7", source="7", target="8"),
                Edge(id="8", source="8", target="9"),
                Edge(id="9", source="9", target="10"),
                Edge(id="10", source="10", target="11"),
                Edge(id="11", source="11", target="12"),
                Edge(id="12", source="12", target="13"),
                Edge(id="13", source="13", target="14"),
                Edge(id="14", source="14", target="15"),
                Edge(id="15", source="15", target="16"),
                Edge(id="16", source="16", target="17"),
                Edge(id="17", source="17", target="18"),
                Edge(id="18", source="18", target="19"),
                Edge(id="19", source="19", target="20"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "XXX"},
                ),
                Node(
                    id="4",
                    type="splitmuxsink",
                    data={"location": "/tmp/output_%02d.mp4"},
                ),
                Node(id="8", type="gvadetect", data={}),
                Node(id="10", type="gvatrack", data={}),
                Node(id="11", type="gvaclassify", data={}),
                Node(id="13", type="gvawatermark", data={}),
                Node(id="14", type="gvafpscounter", data={}),
                Node(id="15", type="gvametaconvert", data={}),
                Node(id="16", type="gvametapublish", data={}),
                Node(id="20", type="filesink", data={"location": "/tmp/YYY"}),
            ],
            edges=[
                Edge(id="0", source="0", target="4"),
                Edge(id="1", source="0", target="8"),
                Edge(id="2", source="8", target="10"),
                Edge(id="3", source="10", target="11"),
                Edge(id="4", source="11", target="13"),
                Edge(id="5", source="13", target="14"),
                Edge(id="6", source="14", target="15"),
                Edge(id="7", source="15", target="16"),
                Edge(id="8", source="16", target="20"),
            ],
        ),
    ),
    # SmartNVR Analytics Branch
    ParseTestCase(
        r"filesrc location=/tmp/${VIDEO} ! qtdemux ! h264parse ! "
        r"tee name=t0 ! queue2 ! splitmuxsink location=/tmp/$(uuid).mp4 "
        r"t0. ! queue2 ! vah264dec ! video/x-raw\(memory:VAMemory\) ! "
        r"gvafpscounter starting-frame=500 ! "
        r"gvadetect model=/models/${MODEL_YOLOv5s_416}+PROC model-proc=/models/proc/${MODEL_YOLOv5s_416} "
        r"model-instance-id=detect0 pre-process-backend=va-surface-sharing device=GPU "
        r"batch-size=0 inference-interval=3 nireq=0 ! queue2 ! "
        r"gvatrack tracking-type=short-term-imageless ! queue2 ! "
        r"gvaclassify model=/models/${MODEL_RESNET}+PROC model-proc=/models/proc/${MODEL_RESNET} "
        r"model-instance-id=classify0 pre-process-backend=va-surface-sharing device=GPU "
        r"batch-size=0 inference-interval=3 nireq=0 reclassify-interval=1 ! queue2 ! "
        r"gvawatermark ! "
        r"gvametaconvert format=json json-indent=4 ! "
        r"gvametapublish method=file file-path=/dev/null ! "
        r"vapostproc ! video/x-raw\(memory:VAMemory\),width=320,height=240 ! fakesink",
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="filesrc",
                    data={"location": "${VIDEO}"},
                ),
                Node(id="1", type="qtdemux", data={}),
                Node(id="2", type="h264parse", data={}),
                Node(id="3", type="tee", data={"name": "t0"}),
                Node(id="4", type="queue2", data={}),
                Node(
                    id="5",
                    type="splitmuxsink",
                    data={"location": "/tmp/$(uuid).mp4"},
                ),
                Node(id="6", type="queue2", data={}),
                Node(id="7", type="vah264dec", data={}),
                Node(
                    id="8",
                    type="video/x-raw\\(memory:VAMemory\\)",
                    data={},
                ),
                Node(
                    id="9",
                    type="gvafpscounter",
                    data={"starting-frame": "500"},
                ),
                Node(
                    id="10",
                    type="gvadetect",
                    data={
                        "model": "${MODEL_YOLOv5s_416}+PROC",
                        "model-instance-id": "detect0",
                        "pre-process-backend": "va-surface-sharing",
                        "device": "GPU",
                        "batch-size": "0",
                        "inference-interval": "3",
                        "nireq": "0",
                    },
                ),
                Node(id="11", type="queue2", data={}),
                Node(
                    id="12",
                    type="gvatrack",
                    data={"tracking-type": "short-term-imageless"},
                ),
                Node(id="13", type="queue2", data={}),
                Node(
                    id="14",
                    type="gvaclassify",
                    data={
                        "model": "${MODEL_RESNET}+PROC",
                        "model-instance-id": "classify0",
                        "pre-process-backend": "va-surface-sharing",
                        "device": "GPU",
                        "batch-size": "0",
                        "inference-interval": "3",
                        "nireq": "0",
                        "reclassify-interval": "1",
                    },
                ),
                Node(id="15", type="queue2", data={}),
                Node(id="16", type="gvawatermark", data={}),
                Node(
                    id="17",
                    type="gvametaconvert",
                    data={"format": "json", "json-indent": "4"},
                ),
                Node(
                    id="18",
                    type="gvametapublish",
                    data={"method": "file", "file-path": "/dev/null"},
                ),
                Node(id="19", type="vapostproc", data={}),
                Node(
                    id="20",
                    type="video/x-raw\\(memory:VAMemory\\)",
                    data={"__node_kind": "caps", "width": "320", "height": "240"},
                ),
                Node(id="21", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="3", target="6"),
                Edge(id="6", source="6", target="7"),
                Edge(id="7", source="7", target="8"),
                Edge(id="8", source="8", target="9"),
                Edge(id="9", source="9", target="10"),
                Edge(id="10", source="10", target="11"),
                Edge(id="11", source="11", target="12"),
                Edge(id="12", source="12", target="13"),
                Edge(id="13", source="13", target="14"),
                Edge(id="14", source="14", target="15"),
                Edge(id="15", source="15", target="16"),
                Edge(id="16", source="16", target="17"),
                Edge(id="17", source="17", target="18"),
                Edge(id="18", source="18", target="19"),
                Edge(id="19", source="19", target="20"),
                Edge(id="20", source="20", target="21"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "${VIDEO}"},
                ),
                Node(
                    id="5",
                    type="splitmuxsink",
                    data={"location": "/tmp/$(uuid).mp4"},
                ),
                Node(
                    id="9",
                    type="gvafpscounter",
                    data={"starting-frame": "500"},
                ),
                Node(
                    id="10",
                    type="gvadetect",
                    data={
                        "model": "${MODEL_YOLOv5s_416}+PROC",
                        "model-instance-id": "detect0",
                        "pre-process-backend": "va-surface-sharing",
                        "device": "GPU",
                        "batch-size": "0",
                        "inference-interval": "3",
                        "nireq": "0",
                    },
                ),
                Node(
                    id="12",
                    type="gvatrack",
                    data={"tracking-type": "short-term-imageless"},
                ),
                Node(
                    id="14",
                    type="gvaclassify",
                    data={
                        "model": "${MODEL_RESNET}+PROC",
                        "model-instance-id": "classify0",
                        "pre-process-backend": "va-surface-sharing",
                        "device": "GPU",
                        "batch-size": "0",
                        "inference-interval": "3",
                        "nireq": "0",
                        "reclassify-interval": "1",
                    },
                ),
                Node(id="16", type="gvawatermark", data={}),
                Node(
                    id="17",
                    type="gvametaconvert",
                    data={"format": "json", "json-indent": "4"},
                ),
                Node(
                    id="18",
                    type="gvametapublish",
                    data={"method": "file", "file-path": "/dev/null"},
                ),
                Node(id="21", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="5"),
                Edge(id="1", source="0", target="9"),
                Edge(id="2", source="9", target="10"),
                Edge(id="3", source="10", target="12"),
                Edge(id="4", source="12", target="14"),
                Edge(id="5", source="14", target="16"),
                Edge(id="6", source="16", target="17"),
                Edge(id="7", source="17", target="18"),
                Edge(id="8", source="18", target="21"),
            ],
        ),
    ),
    # SmartNVR Media-only Branch
    ParseTestCase(
        r"filesrc location=/tmp/${VIDEO} ! qtdemux ! h264parse ! "
        r"tee name=t0 ! queue2 ! splitmuxsink location=/tmp/$(uuid).mp4 "
        r"t0. ! queue2 ! vah264dec ! video/x-raw\(memory:VAMemory\) ! "
        r"gvafpscounter starting-frame=500 ! "
        r"vapostproc ! video/x-raw\(memory:VAMemory\),width=320,height=240 ! fakesink",
        Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "${VIDEO}"}),
                Node(id="1", type="qtdemux", data={}),
                Node(id="2", type="h264parse", data={}),
                Node(id="3", type="tee", data={"name": "t0"}),
                Node(id="4", type="queue2", data={}),
                Node(
                    id="5",
                    type="splitmuxsink",
                    data={"location": "/tmp/$(uuid).mp4"},
                ),
                Node(id="6", type="queue2", data={}),
                Node(id="7", type="vah264dec", data={}),
                Node(id="8", type="video/x-raw\\(memory:VAMemory\\)", data={}),
                Node(id="9", type="gvafpscounter", data={"starting-frame": "500"}),
                Node(id="10", type="vapostproc", data={}),
                Node(
                    id="11",
                    type="video/x-raw\\(memory:VAMemory\\)",
                    data={"__node_kind": "caps", "width": "320", "height": "240"},
                ),
                Node(id="12", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="3", target="6"),
                Edge(id="6", source="6", target="7"),
                Edge(id="7", source="7", target="8"),
                Edge(id="8", source="8", target="9"),
                Edge(id="9", source="9", target="10"),
                Edge(id="10", source="10", target="11"),
                Edge(id="11", source="11", target="12"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "${VIDEO}"},
                ),
                Node(
                    id="5",
                    type="splitmuxsink",
                    data={"location": "/tmp/$(uuid).mp4"},
                ),
                Node(id="9", type="gvafpscounter", data={"starting-frame": "500"}),
                Node(id="12", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="5"),
                Edge(id="1", source="0", target="9"),
                Edge(id="2", source="9", target="12"),
            ],
        ),
    ),
    # Magic 9 Light
    ParseTestCase(
        r"filesrc location=/tmp/${VIDEO} ! h265parse ! vah265dec ! "
        r"capsfilter caps=\"video/x-raw(memory:VAMemory)\" ! queue ! "
        r"gvadetect model=/models/${MODEL_YOLOv11n}+PROC model-proc=/models/proc/${MODEL_YOLOv11n} "
        r"device=GPU pre-process-backend=va-surface-sharing "
        r"nireq=2 ie-config=NUM_STREAMS=2 batch-size=8 inference-interval=3 threshold=0.5 model-instance-id=yolov11n ! "
        r"queue ! "
        r"gvatrack tracking-type=1 config=tracking_per_class=false ! queue ! "
        r"gvaclassify model=/models/${MODEL_RESNET}+PROC model-proc=/models/proc/${MODEL_RESNET} "
        r"device=GPU pre-process-backend=va-surface-sharing "
        r"nireq=2 ie-config=NUM_STREAMS=2 batch-size=8 inference-interval=3 inference-region=1 "
        r"model-instance-id=resnet50 ! queue ! "
        r"gvafpscounter starting-frame=2000 ! fakesink sync=false async=false",
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="filesrc",
                    data={"location": "${VIDEO}"},
                ),
                Node(id="1", type="h265parse", data={}),
                Node(id="2", type="vah265dec", data={}),
                Node(
                    id="3",
                    type="capsfilter",
                    data={"caps": '\\"video/x-raw(memory:VAMemory)\\"'},
                ),
                Node(id="4", type="queue", data={}),
                Node(
                    id="5",
                    type="gvadetect",
                    data={
                        "model": "${MODEL_YOLOv11n}+PROC",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "nireq": "2",
                        "ie-config": "NUM_STREAMS=2",
                        "batch-size": "8",
                        "inference-interval": "3",
                        "threshold": "0.5",
                        "model-instance-id": "yolov11n",
                    },
                ),
                Node(id="6", type="queue", data={}),
                Node(
                    id="7",
                    type="gvatrack",
                    data={
                        "tracking-type": "1",
                        "config": "tracking_per_class=false",
                    },
                ),
                Node(id="8", type="queue", data={}),
                Node(
                    id="9",
                    type="gvaclassify",
                    data={
                        "model": "${MODEL_RESNET}+PROC",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "nireq": "2",
                        "ie-config": "NUM_STREAMS=2",
                        "batch-size": "8",
                        "inference-interval": "3",
                        "inference-region": "1",
                        "model-instance-id": "resnet50",
                    },
                ),
                Node(id="10", type="queue", data={}),
                Node(
                    id="11",
                    type="gvafpscounter",
                    data={"starting-frame": "2000"},
                ),
                Node(
                    id="12",
                    type="fakesink",
                    data={"sync": "false", "async": "false"},
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="5", target="6"),
                Edge(id="6", source="6", target="7"),
                Edge(id="7", source="7", target="8"),
                Edge(id="8", source="8", target="9"),
                Edge(id="9", source="9", target="10"),
                Edge(id="10", source="10", target="11"),
                Edge(id="11", source="11", target="12"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "${VIDEO}"},
                ),
                Node(
                    id="5",
                    type="gvadetect",
                    data={
                        "model": "${MODEL_YOLOv11n}+PROC",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "nireq": "2",
                        "ie-config": "NUM_STREAMS=2",
                        "batch-size": "8",
                        "inference-interval": "3",
                        "threshold": "0.5",
                        "model-instance-id": "yolov11n",
                    },
                ),
                Node(
                    id="7",
                    type="gvatrack",
                    data={
                        "tracking-type": "1",
                        "config": "tracking_per_class=false",
                    },
                ),
                Node(
                    id="9",
                    type="gvaclassify",
                    data={
                        "model": "${MODEL_RESNET}+PROC",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "nireq": "2",
                        "ie-config": "NUM_STREAMS=2",
                        "batch-size": "8",
                        "inference-interval": "3",
                        "inference-region": "1",
                        "model-instance-id": "resnet50",
                    },
                ),
                Node(
                    id="11",
                    type="gvafpscounter",
                    data={"starting-frame": "2000"},
                ),
                Node(
                    id="12",
                    type="fakesink",
                    data={"sync": "false", "async": "false"},
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="5"),
                Edge(id="1", source="5", target="7"),
                Edge(id="2", source="7", target="9"),
                Edge(id="3", source="9", target="11"),
                Edge(id="4", source="11", target="12"),
            ],
        ),
    ),
    # Magic 9 Medium
    ParseTestCase(
        r"filesrc location=/tmp/${VIDEO} ! h265parse ! vah265dec ! "
        r"capsfilter caps=\"video/x-raw(memory:VAMemory)\" ! queue ! "
        r"gvadetect model=/models/${MODEL_YOLOv5m}+PROC model-proc=/models/proc/${MODEL_YOLOv5m} "
        r"device=GPU pre-process-backend=va-surface-sharing "
        r"nireq=2 ie-config=NUM_STREAMS=2 batch-size=8 inference-interval=3 threshold=0.5 model-instance-id=yolov5m ! "
        r"queue ! "
        r"gvatrack tracking-type=1 config=tracking_per_class=false ! queue ! "
        r"gvaclassify model=/models/${MODEL_RESNET}+PROC model-proc=/models/proc/${MODEL_RESNET} "
        r"device=GPU pre-process-backend=va-surface-sharing "
        r"nireq=2 ie-config=NUM_STREAMS=2 batch-size=8 inference-interval=3 inference-region=1 "
        r"model-instance-id=resnet50 ! queue ! "
        r"gvaclassify model=/models/${MODEL_MOBILENET}+PROC model-proc=/models/proc/${MODEL_MOBILENET} "
        r"device=GPU pre-process-backend=va-surface-sharing "
        r"nireq=2 ie-config=NUM_STREAMS=2 batch-size=8 inference-interval=3 inference-region=1 "
        r"model-instance-id=mobilenetv2 ! queue ! "
        r"gvafpscounter starting-frame=2000 ! fakesink sync=false async=false",
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="filesrc",
                    data={"location": "${VIDEO}"},
                ),
                Node(id="1", type="h265parse", data={}),
                Node(id="2", type="vah265dec", data={}),
                Node(
                    id="3",
                    type="capsfilter",
                    data={"caps": '\\"video/x-raw(memory:VAMemory)\\"'},
                ),
                Node(id="4", type="queue", data={}),
                Node(
                    id="5",
                    type="gvadetect",
                    data={
                        "model": "${MODEL_YOLOv5m}+PROC",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "nireq": "2",
                        "ie-config": "NUM_STREAMS=2",
                        "batch-size": "8",
                        "inference-interval": "3",
                        "threshold": "0.5",
                        "model-instance-id": "yolov5m",
                    },
                ),
                Node(id="6", type="queue", data={}),
                Node(
                    id="7",
                    type="gvatrack",
                    data={
                        "tracking-type": "1",
                        "config": "tracking_per_class=false",
                    },
                ),
                Node(id="8", type="queue", data={}),
                Node(
                    id="9",
                    type="gvaclassify",
                    data={
                        "model": "${MODEL_RESNET}+PROC",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "nireq": "2",
                        "ie-config": "NUM_STREAMS=2",
                        "batch-size": "8",
                        "inference-interval": "3",
                        "inference-region": "1",
                        "model-instance-id": "resnet50",
                    },
                ),
                Node(id="10", type="queue", data={}),
                Node(
                    id="11",
                    type="gvaclassify",
                    data={
                        "model": "${MODEL_MOBILENET}+PROC",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "nireq": "2",
                        "ie-config": "NUM_STREAMS=2",
                        "batch-size": "8",
                        "inference-interval": "3",
                        "inference-region": "1",
                        "model-instance-id": "mobilenetv2",
                    },
                ),
                Node(id="12", type="queue", data={}),
                Node(
                    id="13",
                    type="gvafpscounter",
                    data={"starting-frame": "2000"},
                ),
                Node(
                    id="14",
                    type="fakesink",
                    data={"sync": "false", "async": "false"},
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="5", target="6"),
                Edge(id="6", source="6", target="7"),
                Edge(id="7", source="7", target="8"),
                Edge(id="8", source="8", target="9"),
                Edge(id="9", source="9", target="10"),
                Edge(id="10", source="10", target="11"),
                Edge(id="11", source="11", target="12"),
                Edge(id="12", source="12", target="13"),
                Edge(id="13", source="13", target="14"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "${VIDEO}"},
                ),
                Node(
                    id="5",
                    type="gvadetect",
                    data={
                        "model": "${MODEL_YOLOv5m}+PROC",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "nireq": "2",
                        "ie-config": "NUM_STREAMS=2",
                        "batch-size": "8",
                        "inference-interval": "3",
                        "threshold": "0.5",
                        "model-instance-id": "yolov5m",
                    },
                ),
                Node(
                    id="7",
                    type="gvatrack",
                    data={
                        "tracking-type": "1",
                        "config": "tracking_per_class=false",
                    },
                ),
                Node(
                    id="9",
                    type="gvaclassify",
                    data={
                        "model": "${MODEL_RESNET}+PROC",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "nireq": "2",
                        "ie-config": "NUM_STREAMS=2",
                        "batch-size": "8",
                        "inference-interval": "3",
                        "inference-region": "1",
                        "model-instance-id": "resnet50",
                    },
                ),
                Node(
                    id="11",
                    type="gvaclassify",
                    data={
                        "model": "${MODEL_MOBILENET}+PROC",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "nireq": "2",
                        "ie-config": "NUM_STREAMS=2",
                        "batch-size": "8",
                        "inference-interval": "3",
                        "inference-region": "1",
                        "model-instance-id": "mobilenetv2",
                    },
                ),
                Node(
                    id="13",
                    type="gvafpscounter",
                    data={"starting-frame": "2000"},
                ),
                Node(
                    id="14",
                    type="fakesink",
                    data={"sync": "false", "async": "false"},
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="5"),
                Edge(id="1", source="5", target="7"),
                Edge(id="2", source="7", target="9"),
                Edge(id="3", source="9", target="11"),
                Edge(id="4", source="11", target="13"),
                Edge(id="5", source="13", target="14"),
            ],
        ),
    ),
    # Magic 9 Heavy
    ParseTestCase(
        r"filesrc location=/tmp/${VIDEO} ! h265parse ! vah265dec ! "
        r"capsfilter caps=\"video/x-raw(memory:VAMemory)\" ! queue ! "
        r"gvadetect model=/models/${MODEL_YOLOv11n}+PROC model-proc=/models/proc/${MODEL_YOLOv11n} "
        r"device=GPU pre-process-backend=va-surface-sharing "
        r"nireq=2 ie-config=NUM_STREAMS=2 batch-size=8 inference-interval=3 threshold=0.5 model-instance-id=yolov11m ! "
        r"queue ! "
        r"gvatrack tracking-type=1 config=tracking_per_class=false ! queue ! "
        r"gvaclassify model=/models/${MODEL_RESNET}+PROC model-proc=/models/proc/${MODEL_RESNET} "
        r"device=GPU pre-process-backend=va-surface-sharing "
        r"nireq=2 ie-config=NUM_STREAMS=2 batch-size=8 inference-interval=3 inference-region=1 "
        r"model-instance-id=resnet50 ! queue ! "
        r"gvaclassify model=/models/${MODEL_MOBILENET}+PROC model-proc=/models/proc/${MODEL_MOBILENET} "
        r"device=GPU pre-process-backend=va-surface-sharing "
        r"nireq=2 ie-config=NUM_STREAMS=2 batch-size=8 inference-interval=3 inference-region=1 "
        r"model-instance-id=mobilenetv2 ! queue ! "
        r"gvafpscounter starting-frame=2000 ! fakesink sync=false async=false",
        Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "${VIDEO}"}),
                Node(id="1", type="h265parse", data={}),
                Node(id="2", type="vah265dec", data={}),
                Node(
                    id="3",
                    type="capsfilter",
                    data={"caps": '\\"video/x-raw(memory:VAMemory)\\"'},
                ),
                Node(id="4", type="queue", data={}),
                Node(
                    id="5",
                    type="gvadetect",
                    data={
                        "model": "${MODEL_YOLOv11n}+PROC",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "nireq": "2",
                        "ie-config": "NUM_STREAMS=2",
                        "batch-size": "8",
                        "inference-interval": "3",
                        "threshold": "0.5",
                        "model-instance-id": "yolov11m",
                    },
                ),
                Node(id="6", type="queue", data={}),
                Node(
                    id="7",
                    type="gvatrack",
                    data={
                        "tracking-type": "1",
                        "config": "tracking_per_class=false",
                    },
                ),
                Node(id="8", type="queue", data={}),
                Node(
                    id="9",
                    type="gvaclassify",
                    data={
                        "model": "${MODEL_RESNET}+PROC",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "nireq": "2",
                        "ie-config": "NUM_STREAMS=2",
                        "batch-size": "8",
                        "inference-interval": "3",
                        "inference-region": "1",
                        "model-instance-id": "resnet50",
                    },
                ),
                Node(id="10", type="queue", data={}),
                Node(
                    id="11",
                    type="gvaclassify",
                    data={
                        "model": "${MODEL_MOBILENET}+PROC",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "nireq": "2",
                        "ie-config": "NUM_STREAMS=2",
                        "batch-size": "8",
                        "inference-interval": "3",
                        "inference-region": "1",
                        "model-instance-id": "mobilenetv2",
                    },
                ),
                Node(id="12", type="queue", data={}),
                Node(id="13", type="gvafpscounter", data={"starting-frame": "2000"}),
                Node(
                    id="14", type="fakesink", data={"sync": "false", "async": "false"}
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="5", target="6"),
                Edge(id="6", source="6", target="7"),
                Edge(id="7", source="7", target="8"),
                Edge(id="8", source="8", target="9"),
                Edge(id="9", source="9", target="10"),
                Edge(id="10", source="10", target="11"),
                Edge(id="11", source="11", target="12"),
                Edge(id="12", source="12", target="13"),
                Edge(id="13", source="13", target="14"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "${VIDEO}"},
                ),
                Node(
                    id="5",
                    type="gvadetect",
                    data={
                        "model": "${MODEL_YOLOv11n}+PROC",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "nireq": "2",
                        "ie-config": "NUM_STREAMS=2",
                        "batch-size": "8",
                        "inference-interval": "3",
                        "threshold": "0.5",
                        "model-instance-id": "yolov11m",
                    },
                ),
                Node(
                    id="7",
                    type="gvatrack",
                    data={
                        "tracking-type": "1",
                        "config": "tracking_per_class=false",
                    },
                ),
                Node(
                    id="9",
                    type="gvaclassify",
                    data={
                        "model": "${MODEL_RESNET}+PROC",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "nireq": "2",
                        "ie-config": "NUM_STREAMS=2",
                        "batch-size": "8",
                        "inference-interval": "3",
                        "inference-region": "1",
                        "model-instance-id": "resnet50",
                    },
                ),
                Node(
                    id="11",
                    type="gvaclassify",
                    data={
                        "model": "${MODEL_MOBILENET}+PROC",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "nireq": "2",
                        "ie-config": "NUM_STREAMS=2",
                        "batch-size": "8",
                        "inference-interval": "3",
                        "inference-region": "1",
                        "model-instance-id": "mobilenetv2",
                    },
                ),
                Node(
                    id="13",
                    type="gvafpscounter",
                    data={"starting-frame": "2000"},
                ),
                Node(
                    id="14",
                    type="fakesink",
                    data={"sync": "false", "async": "false"},
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="5"),
                Edge(id="1", source="5", target="7"),
                Edge(id="2", source="7", target="9"),
                Edge(id="3", source="9", target="11"),
                Edge(id="4", source="11", target="13"),
                Edge(id="5", source="13", target="14"),
            ],
        ),
    ),
    # Simple Video Structuration
    ParseTestCase(
        r"filesrc location=/tmp/${VIDEO} ! qtdemux ! h264parse ! vaapidecodebin ! "
        r"vapostproc ! video/x-raw\(memory:VAMemory\) ! "
        r"gvafpscounter starting-frame=500 ! "
        r"gvadetect model=/models/${LPR_MODEL} model-instance-id=detect0 "
        r"pre-process-backend=va-surface-sharing device=GPU batch-size=0 inference-interval=3 nireq=0 ! "
        r"queue2 ! gvatrack tracking-type=short-term-imageless ! queue2 ! "
        r"gvaclassify model=/models/${OCR_MODEL} model-instance-id=classify0 "
        r"pre-process-backend=va-surface-sharing device=GPU batch-size=0 inference-interval=3 nireq=0 "
        r"reclassify-interval=1 ! queue2 ! gvawatermark ! gvametaconvert format=json json-indent=4 ! "
        r"gvametapublish method=file file-path=/dev/null ! "
        r"fakesink",
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="filesrc",
                    data={"location": "${VIDEO}"},
                ),
                Node(id="1", type="qtdemux", data={}),
                Node(id="2", type="h264parse", data={}),
                Node(id="3", type="vaapidecodebin", data={}),
                Node(id="4", type="vapostproc", data={}),
                Node(id="5", type="video/x-raw\\(memory:VAMemory\\)", data={}),
                Node(
                    id="6",
                    type="gvafpscounter",
                    data={"starting-frame": "500"},
                ),
                Node(
                    id="7",
                    type="gvadetect",
                    data={
                        "model": "${LPR_MODEL}",
                        "model-instance-id": "detect0",
                        "pre-process-backend": "va-surface-sharing",
                        "device": "GPU",
                        "batch-size": "0",
                        "inference-interval": "3",
                        "nireq": "0",
                    },
                ),
                Node(id="8", type="queue2", data={}),
                Node(
                    id="9",
                    type="gvatrack",
                    data={"tracking-type": "short-term-imageless"},
                ),
                Node(id="10", type="queue2", data={}),
                Node(
                    id="11",
                    type="gvaclassify",
                    data={
                        "model": "${OCR_MODEL}",
                        "model-instance-id": "classify0",
                        "pre-process-backend": "va-surface-sharing",
                        "device": "GPU",
                        "batch-size": "0",
                        "inference-interval": "3",
                        "nireq": "0",
                        "reclassify-interval": "1",
                    },
                ),
                Node(id="12", type="queue2", data={}),
                Node(id="13", type="gvawatermark", data={}),
                Node(
                    id="14",
                    type="gvametaconvert",
                    data={"format": "json", "json-indent": "4"},
                ),
                Node(
                    id="15",
                    type="gvametapublish",
                    data={"method": "file", "file-path": "/dev/null"},
                ),
                Node(id="16", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="5", target="6"),
                Edge(id="6", source="6", target="7"),
                Edge(id="7", source="7", target="8"),
                Edge(id="8", source="8", target="9"),
                Edge(id="9", source="9", target="10"),
                Edge(id="10", source="10", target="11"),
                Edge(id="11", source="11", target="12"),
                Edge(id="12", source="12", target="13"),
                Edge(id="13", source="13", target="14"),
                Edge(id="14", source="14", target="15"),
                Edge(id="15", source="15", target="16"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "${VIDEO}"},
                ),
                Node(
                    id="6",
                    type="gvafpscounter",
                    data={"starting-frame": "500"},
                ),
                Node(
                    id="7",
                    type="gvadetect",
                    data={
                        "model": "${LPR_MODEL}",
                        "model-instance-id": "detect0",
                        "pre-process-backend": "va-surface-sharing",
                        "device": "GPU",
                        "batch-size": "0",
                        "inference-interval": "3",
                        "nireq": "0",
                    },
                ),
                Node(
                    id="9",
                    type="gvatrack",
                    data={"tracking-type": "short-term-imageless"},
                ),
                Node(
                    id="11",
                    type="gvaclassify",
                    data={
                        "model": "${OCR_MODEL}",
                        "model-instance-id": "classify0",
                        "pre-process-backend": "va-surface-sharing",
                        "device": "GPU",
                        "batch-size": "0",
                        "inference-interval": "3",
                        "nireq": "0",
                        "reclassify-interval": "1",
                    },
                ),
                Node(id="13", type="gvawatermark", data={}),
                Node(
                    id="14",
                    type="gvametaconvert",
                    data={"format": "json", "json-indent": "4"},
                ),
                Node(
                    id="15",
                    type="gvametapublish",
                    data={"method": "file", "file-path": "/dev/null"},
                ),
                Node(id="16", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="6"),
                Edge(id="1", source="6", target="7"),
                Edge(id="2", source="7", target="9"),
                Edge(id="3", source="9", target="11"),
                Edge(id="4", source="11", target="13"),
                Edge(id="5", source="13", target="14"),
                Edge(id="6", source="14", target="15"),
                Edge(id="7", source="15", target="16"),
            ],
        ),
    ),
    # Human Pose Pipeline
    ParseTestCase(
        r"filesrc location=/tmp/${VIDEO} ! qtdemux ! h264parse ! vah264dec ! "
        r"video/x-raw(memory:VAMemory) ! "
        r"gvafpscounter starting-frame=500 ! "
        r"gvadetect model=/models/${YOLO11n_POST_MODEL} "
        r"device=GPU pre-process-backend=va-surface-sharing "
        r"model-instance-id=yolo11-pose ! queue2 ! "
        r"gvatrack tracking-type=short-term-imageless ! "
        r"gvawatermark ! gvametaconvert format=json json-indent=4 ! "
        r"gvametapublish method=file file-path=/dev/null ! "
        r"fakesink",
        Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "${VIDEO}"}),
                Node(id="1", type="qtdemux", data={}),
                Node(id="2", type="h264parse", data={}),
                Node(id="3", type="vah264dec", data={}),
                Node(id="4", type="video/x-raw(memory:VAMemory)", data={}),
                Node(
                    id="5",
                    type="gvafpscounter",
                    data={"starting-frame": "500"},
                ),
                Node(
                    id="6",
                    type="gvadetect",
                    data={
                        "model": "${YOLO11n_POST_MODEL}",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "model-instance-id": "yolo11-pose",
                    },
                ),
                Node(id="7", type="queue2", data={}),
                Node(
                    id="8",
                    type="gvatrack",
                    data={"tracking-type": "short-term-imageless"},
                ),
                Node(id="9", type="gvawatermark", data={}),
                Node(
                    id="10",
                    type="gvametaconvert",
                    data={"format": "json", "json-indent": "4"},
                ),
                Node(
                    id="11",
                    type="gvametapublish",
                    data={"method": "file", "file-path": "/dev/null"},
                ),
                Node(id="12", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="5", target="6"),
                Edge(id="6", source="6", target="7"),
                Edge(id="7", source="7", target="8"),
                Edge(id="8", source="8", target="9"),
                Edge(id="9", source="9", target="10"),
                Edge(id="10", source="10", target="11"),
                Edge(id="11", source="11", target="12"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "${VIDEO}"},
                ),
                Node(
                    id="5",
                    type="gvafpscounter",
                    data={"starting-frame": "500"},
                ),
                Node(
                    id="6",
                    type="gvadetect",
                    data={
                        "model": "${YOLO11n_POST_MODEL}",
                        "device": "GPU",
                        "pre-process-backend": "va-surface-sharing",
                        "model-instance-id": "yolo11-pose",
                    },
                ),
                Node(
                    id="8",
                    type="gvatrack",
                    data={"tracking-type": "short-term-imageless"},
                ),
                Node(id="9", type="gvawatermark", data={}),
                Node(
                    id="10",
                    type="gvametaconvert",
                    data={"format": "json", "json-indent": "4"},
                ),
                Node(
                    id="11",
                    type="gvametapublish",
                    data={"method": "file", "file-path": "/dev/null"},
                ),
                Node(id="12", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="5"),
                Edge(id="1", source="5", target="6"),
                Edge(id="2", source="6", target="8"),
                Edge(id="3", source="8", target="9"),
                Edge(id="4", source="9", target="10"),
                Edge(id="5", source="10", target="11"),
                Edge(id="6", source="11", target="12"),
            ],
        ),
    ),
    # Video Decode Pipeline
    ParseTestCase(
        r"filesrc location=/tmp/${VIDEO} ! qtdemux ! h264parse ! vah264dec ! "
        r"video/x-raw\(memory:VAMemory\) ! "
        r"gvafpscounter starting-frame=500 ! "
        r"fakesink",
        Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "${VIDEO}"}),
                Node(id="1", type="qtdemux", data={}),
                Node(id="2", type="h264parse", data={}),
                Node(id="3", type="vah264dec", data={}),
                Node(
                    id="4",
                    type="video/x-raw\\(memory:VAMemory\\)",
                    data={},
                ),
                Node(
                    id="5",
                    type="gvafpscounter",
                    data={"starting-frame": "500"},
                ),
                Node(id="6", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="5", target="6"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "${VIDEO}"},
                ),
                Node(
                    id="5",
                    type="gvafpscounter",
                    data={"starting-frame": "500"},
                ),
                Node(id="6", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="5"),
                Edge(id="1", source="5", target="6"),
            ],
        ),
    ),
    # Video Decode Scale Pipeline
    ParseTestCase(
        r"filesrc location=/tmp/${VIDEO} ! qtdemux ! h264parse ! vah264dec ! "
        r"video/x-raw\(memory:VAMemory\) ! "
        r"gvafpscounter starting-frame=500 ! "
        r"vapostproc ! video/x-raw\(memory:VAMemory\),width=320,height=240 ! fakesink",
        Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "${VIDEO}"}),
                Node(id="1", type="qtdemux", data={}),
                Node(id="2", type="h264parse", data={}),
                Node(id="3", type="vah264dec", data={}),
                Node(id="4", type="video/x-raw\\(memory:VAMemory\\)", data={}),
                Node(id="5", type="gvafpscounter", data={"starting-frame": "500"}),
                Node(id="6", type="vapostproc", data={}),
                Node(
                    id="7",
                    type="video/x-raw\\(memory:VAMemory\\)",
                    data={"__node_kind": "caps", "width": "320", "height": "240"},
                ),
                Node(id="8", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="5", target="6"),
                Edge(id="6", source="6", target="7"),
                Edge(id="7", source="7", target="8"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "${VIDEO}"},
                ),
                Node(id="5", type="gvafpscounter", data={"starting-frame": "500"}),
                Node(id="8", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="5"),
                Edge(id="1", source="5", target="8"),
            ],
        ),
    ),
    # Caps without parentheses, width/height
    ParseTestCase(
        r"filesrc ! video/x-raw,width=320,height=240 ! fakesink",
        Graph(
            nodes=[
                Node(id="0", type="filesrc", data={}),
                Node(
                    id="1",
                    type="video/x-raw",
                    data={"__node_kind": "caps", "width": "320", "height": "240"},
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0", type="source", data={"kind": InputKind.VIDEO, "source": ""}
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="2"),
            ],
        ),
    ),
    # Caps with memory feature, simple numeric props
    ParseTestCase(
        r"filesrc ! video/x-raw(memory:NVMM),format=UYVY,width=2592,height=1944,framerate=28/1 ! fakesink",
        Graph(
            nodes=[
                Node(id="0", type="filesrc", data={}),
                Node(
                    id="1",
                    type="video/x-raw(memory:NVMM)",
                    data={
                        "__node_kind": "caps",
                        "format": "UYVY",
                        "width": "2592",
                        "height": "1944",
                        "framerate": "28/1",
                    },
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0", type="source", data={"kind": InputKind.VIDEO, "source": ""}
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="2"),
            ],
        ),
    ),
    # Caps without memory, with explicit types in values
    ParseTestCase(
        r"filesrc ! video/x-raw,format=(string)UYVY,width=(int)2592,height=(int)1944,framerate=(fraction)28/1 ! fakesink",
        Graph(
            nodes=[
                Node(id="0", type="filesrc", data={}),
                Node(
                    id="1",
                    type="video/x-raw",
                    data={
                        "__node_kind": "caps",
                        "format": "(string)UYVY",
                        "width": "(int)2592",
                        "height": "(int)1944",
                        "framerate": "(fraction)28/1",
                    },
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0", type="source", data={"kind": InputKind.VIDEO, "source": ""}
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="2"),
            ],
        ),
    ),
    # Caps with memory and explicit types in values
    ParseTestCase(
        r"filesrc ! video/x-raw(memory:NVMM),format=(string)UYVY,width=(int)2592,height=(int)1944,framerate=(fraction)28/1 ! fakesink",
        Graph(
            nodes=[
                Node(id="0", type="filesrc", data={}),
                Node(
                    id="1",
                    type="video/x-raw(memory:NVMM)",
                    data={
                        "__node_kind": "caps",
                        "format": "(string)UYVY",
                        "width": "(int)2592",
                        "height": "(int)1944",
                        "framerate": "(fraction)28/1",
                    },
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0", type="source", data={"kind": InputKind.VIDEO, "source": ""}
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="2"),
            ],
        ),
    ),
    # USB Camera as source
    ParseTestCase(
        r"v4l2src device=/dev/video0 ! decodebin3 ! videoconvert ! video/x-raw ! openh264enc ! h264parse ! "
        r"rtspclientsink protocols=tcp location=rtsp://mediamtx:8554/stream_pipeline-803f3975",
        Graph(
            nodes=[
                Node(id="0", type="v4l2src", data={"device": "/dev/video0"}),
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="videoconvert", data={}),
                Node(id="3", type="video/x-raw", data={}),
                Node(id="4", type="openh264enc", data={}),
                Node(id="5", type="h264parse", data={}),
                Node(
                    id="6",
                    type="rtspclientsink",
                    data={
                        "protocols": "tcp",
                        "location": "rtsp://mediamtx:8554/stream_pipeline-803f3975",
                    },
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="5", target="6"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.CAMERA, "source": "/dev/video0"},
                ),
                Node(
                    id="6",
                    type="rtspclientsink",
                    data={
                        "protocols": "tcp",
                        "location": "rtsp://mediamtx:8554/stream_pipeline-803f3975",
                    },
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="6"),
            ],
        ),
    ),
    # RTSP Camera as source
    ParseTestCase(
        r"rtspsrc location=rtsp://10.91.106.248:8554/cam ! decodebin3 ! videoconvert ! video/x-raw ! openh264enc ! h264parse ! "
        r"rtspclientsink protocols=tcp location=rtsp://mediamtx:8554/stream_pipeline-803f3975",
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="rtspsrc",
                    data={"location": "rtsp://10.91.106.248:8554/cam"},
                ),
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="videoconvert", data={}),
                Node(id="3", type="video/x-raw", data={}),
                Node(id="4", type="openh264enc", data={}),
                Node(id="5", type="h264parse", data={}),
                Node(
                    id="6",
                    type="rtspclientsink",
                    data={
                        "protocols": "tcp",
                        "location": "rtsp://mediamtx:8554/stream_pipeline-803f3975",
                    },
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="5", target="6"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={
                        "kind": InputKind.CAMERA,
                        "source": "rtsp://10.91.106.248:8554/cam",
                    },
                ),
                Node(
                    id="6",
                    type="rtspclientsink",
                    data={
                        "protocols": "tcp",
                        "location": "rtsp://mediamtx:8554/stream_pipeline-803f3975",
                    },
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="6"),
            ],
        ),
    ),
    # GigE Vision camera as source
    ParseTestCase(
        r"aravissrc camera-name=12345678 ! decodebin3 ! videoconvert ! video/x-raw ! openh264enc ! h264parse ! "
        r"rtspclientsink protocols=tcp location=rtsp://mediamtx:8554/stream_pipeline-803f3975",
        Graph(
            nodes=[
                Node(id="0", type="aravissrc", data={"camera-name": "12345678"}),
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="videoconvert", data={}),
                Node(id="3", type="video/x-raw", data={}),
                Node(id="4", type="openh264enc", data={}),
                Node(id="5", type="h264parse", data={}),
                Node(
                    id="6",
                    type="rtspclientsink",
                    data={
                        "protocols": "tcp",
                        "location": "rtsp://mediamtx:8554/stream_pipeline-803f3975",
                    },
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="5", target="6"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.CAMERA, "source": "gige://12345678"},
                ),
                Node(
                    id="6",
                    type="rtspclientsink",
                    data={
                        "protocols": "tcp",
                        "location": "rtsp://mediamtx:8554/stream_pipeline-803f3975",
                    },
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="6"),
            ],
        ),
    ),
]


unsorted_nodes_edges = [
    # gst docs tee example
    ParseTestCase(
        r"filesrc location=/tmp/song.ogg ! decodebin ! tee name=t ! queue ! audioconvert ! audioresample "
        r"! autoaudiosink t. ! queue ! audioconvert ! goom ! videoconvert ! autovideosink",
        Graph(
            nodes=[
                Node(id="1", type="decodebin", data={}),
                Node(id="0", type="filesrc", data={"location": "song.ogg"}),
                Node(id="3", type="queue", data={}),
                Node(id="6", type="autoaudiosink", data={}),
                Node(id="4", type="audioconvert", data={}),
                Node(id="8", type="audioconvert", data={}),
                Node(id="5", type="audioresample", data={}),
                Node(id="7", type="queue", data={}),
                Node(id="11", type="autovideosink", data={}),
                Node(id="9", type="goom", data={}),
                Node(id="2", type="tee", data={"name": "t"}),
                Node(id="10", type="videoconvert", data={}),
            ],
            edges=[
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="0", source="0", target="1"),
                Edge(id="7", source="7", target="8"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="5", target="6"),
                Edge(id="10", source="10", target="11"),
                Edge(id="6", source="2", target="7"),
                Edge(id="9", source="9", target="10"),
                Edge(id="8", source="8", target="9"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "song.ogg"},
                ),
                Node(id="6", type="autoaudiosink", data={}),
                Node(id="11", type="autovideosink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="6"),
                Edge(id="1", source="0", target="11"),
            ],
        ),
    ),
    # gst docs tee example, ids start from 1
    ParseTestCase(
        r"filesrc location=/tmp/song.ogg ! decodebin ! tee name=t ! queue ! audioconvert ! audioresample "
        r"! autoaudiosink t. ! queue ! audioconvert ! goom ! videoconvert ! autovideosink",
        Graph(
            nodes=[
                Node(id="2", type="decodebin", data={}),
                Node(id="1", type="filesrc", data={"location": "song.ogg"}),
                Node(id="4", type="queue", data={}),
                Node(id="7", type="autoaudiosink", data={}),
                Node(id="5", type="audioconvert", data={}),
                Node(id="9", type="audioconvert", data={}),
                Node(id="6", type="audioresample", data={}),
                Node(id="8", type="queue", data={}),
                Node(id="12", type="autovideosink", data={}),
                Node(id="10", type="goom", data={}),
                Node(id="3", type="tee", data={"name": "t"}),
                Node(id="11", type="videoconvert", data={}),
            ],
            edges=[
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="1", source="1", target="2"),
                Edge(id="8", source="8", target="9"),
                Edge(id="5", source="5", target="6"),
                Edge(id="6", source="6", target="7"),
                Edge(id="11", source="11", target="12"),
                Edge(id="7", source="3", target="8"),
                Edge(id="10", source="10", target="11"),
                Edge(id="9", source="9", target="10"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="1",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "song.ogg"},
                ),
                Node(id="7", type="autoaudiosink", data={}),
                Node(id="12", type="autovideosink", data={}),
            ],
            edges=[
                Edge(id="0", source="1", target="7"),
                Edge(id="1", source="1", target="12"),
            ],
        ),
    ),
    # 2 nested tees
    ParseTestCase(
        r"filesrc location=/tmp/song.ogg ! decodebin ! tee name=t ! queue ! audioconvert ! tee name=x ! "
        r"queue ! audiorate ! autoaudiosink x. ! queue ! audioresample ! autoaudiosink t. ! queue "
        r"! audioconvert ! goom ! videoconvert ! autovideosink",
        Graph(
            nodes=[
                Node(id="1", type="decodebin", data={}),
                Node(id="3", type="queue", data={}),
                Node(id="2", type="tee", data={"name": "t"}),
                Node(id="0", type="filesrc", data={"location": "song.ogg"}),
                Node(id="4", type="audioconvert", data={}),
                Node(id="6", type="queue", data={}),
                Node(id="7", type="audiorate", data={}),
                Node(id="5", type="tee", data={"name": "x"}),
                Node(id="9", type="queue", data={}),
                Node(id="10", type="audioresample", data={}),
                Node(id="14", type="goom", data={}),
                Node(id="16", type="autovideosink", data={}),
                Node(id="8", type="autoaudiosink", data={}),
                Node(id="11", type="autoaudiosink", data={}),
                Node(id="12", type="queue", data={}),
                Node(id="13", type="audioconvert", data={}),
                Node(id="15", type="videoconvert", data={}),
            ],
            edges=[
                Edge(id="15", source="15", target="16"),
                Edge(id="1", source="1", target="2"),
                Edge(id="0", source="0", target="1"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="5", target="6"),
                Edge(id="6", source="6", target="7"),
                Edge(id="7", source="7", target="8"),
                Edge(id="13", source="13", target="14"),
                Edge(id="8", source="5", target="9"),
                Edge(id="9", source="9", target="10"),
                Edge(id="10", source="10", target="11"),
                Edge(id="12", source="12", target="13"),
                Edge(id="11", source="2", target="12"),
                Edge(id="14", source="14", target="15"),
            ],
        ),
        Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "song.ogg"},
                ),
                Node(id="8", type="autoaudiosink", data={}),
                Node(id="11", type="autoaudiosink", data={}),
                Node(id="16", type="autovideosink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="8"),
                Edge(id="1", source="0", target="11"),
                Edge(id="2", source="0", target="16"),
            ],
        ),
    ),
]


@dataclass
class GraphTestCase:
    pipeline_description: str
    original_pipeline_graph: Graph
    original_pipeline_graph_simple: Graph
    modified_pipeline_graph_simple: Graph
    modified_pipeline_graph: Graph


# Positive test cases for apply_simple_view_changes
# These test cases verify that property modifications are correctly applied
apply_simple_view_changes_positive_test_cases = [
    # Test case: Modify single node property
    GraphTestCase(
        pipeline_description="test_modify_single_property",
        original_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="queue", data={}),
                Node(id="2", type="gvadetect", data={"model": "yolo", "device": "GPU"}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        ),
        original_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="2", type="gvadetect", data={"model": "yolo", "device": "GPU"}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="2"),
                Edge(id="1", source="2", target="3"),
            ],
        ),
        modified_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(
                    id="2", type="gvadetect", data={"model": "yolo", "device": "CPU"}
                ),  # Changed GPU -> CPU
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="2"),
                Edge(id="1", source="2", target="3"),
            ],
        ),
        modified_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="queue", data={}),
                Node(
                    id="2", type="gvadetect", data={"model": "yolo", "device": "CPU"}
                ),  # Changed GPU -> CPU
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        ),
    ),
    # Test case: Modify multiple node properties
    GraphTestCase(
        pipeline_description="test_modify_multiple_properties",
        original_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "input.mp4"}),
                Node(
                    id="1",
                    type="gvadetect",
                    data={"model": "yolo", "device": "GPU", "threshold": "0.5"},
                ),
                Node(
                    id="2",
                    type="gvaclassify",
                    data={"model": "resnet", "device": "GPU"},
                ),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        ),
        original_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "input.mp4"},
                ),
                Node(
                    id="1",
                    type="gvadetect",
                    data={"model": "yolo", "device": "GPU", "threshold": "0.5"},
                ),
                Node(
                    id="2",
                    type="gvaclassify",
                    data={"model": "resnet", "device": "GPU"},
                ),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        ),
        modified_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "input.mp4"},
                ),
                Node(
                    id="1",
                    type="gvadetect",
                    data={"model": "yolo", "device": "CPU", "threshold": "0.7"},
                ),  # Changed device and threshold
                Node(
                    id="2",
                    type="gvaclassify",
                    data={"model": "mobilenet", "device": "CPU"},
                ),  # Changed model and device
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        ),
        modified_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "input.mp4"}),
                Node(
                    id="1",
                    type="gvadetect",
                    data={"model": "yolo", "device": "CPU", "threshold": "0.7"},
                ),
                Node(
                    id="2",
                    type="gvaclassify",
                    data={"model": "mobilenet", "device": "CPU"},
                ),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        ),
    ),
    # Test case: No changes (identity test)
    GraphTestCase(
        pipeline_description="test_no_changes",
        original_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        original_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        modified_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        modified_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
    ),
    # Test case: Add new property to existing node
    GraphTestCase(
        pipeline_description="test_add_property",
        original_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="queue", data={}),
                Node(id="2", type="gvadetect", data={"model": "yolo"}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        ),
        original_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="2", type="gvadetect", data={"model": "yolo"}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="2"),
                Edge(id="1", source="2", target="3"),
            ],
        ),
        modified_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(
                    id="2", type="gvadetect", data={"model": "yolo", "device": "GPU"}
                ),  # Added device property
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="2"),
                Edge(id="1", source="2", target="3"),
            ],
        ),
        modified_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="queue", data={}),
                Node(
                    id="2", type="gvadetect", data={"model": "yolo", "device": "GPU"}
                ),  # Added device property
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        ),
    ),
    # Test case: Remove property from existing node
    GraphTestCase(
        pipeline_description="test_remove_property",
        original_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(
                    id="1",
                    type="gvadetect",
                    data={"model": "yolo", "device": "GPU", "threshold": "0.5"},
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        original_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(
                    id="1",
                    type="gvadetect",
                    data={"model": "yolo", "device": "GPU", "threshold": "0.5"},
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        modified_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(
                    id="1", type="gvadetect", data={"model": "yolo", "device": "GPU"}
                ),  # Removed threshold property
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        modified_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(
                    id="1", type="gvadetect", data={"model": "yolo", "device": "GPU"}
                ),  # Removed threshold property
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
    ),
    # Test case: Change input source from file to USB camera
    GraphTestCase(
        pipeline_description="test_change_input_source_file_to_usb_camera",
        original_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(
                    id="1",
                    type="gvadetect",
                    data={"model": "yolo", "device": "GPU", "threshold": "0.5"},
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        original_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(
                    id="1",
                    type="gvadetect",
                    data={"model": "yolo", "device": "GPU", "threshold": "0.5"},
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        modified_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.CAMERA, "source": "/dev/video0"},
                ),  # Changed input source to USB camera
                Node(
                    id="1",
                    type="gvadetect",
                    data={"model": "yolo", "device": "GPU", "threshold": "0.5"},
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        modified_pipeline_graph=Graph(
            nodes=[
                Node(
                    id="0", type="v4l2src", data={"device": "/dev/video0"}
                ),  # Changed input source to USB camera
                Node(
                    id="1",
                    type="gvadetect",
                    data={"model": "yolo", "device": "GPU", "threshold": "0.5"},
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
    ),
    # Test case: Change input source from file to RTSP camera
    GraphTestCase(
        pipeline_description="test_change_input_source_file_to_rtsp_camera",
        original_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(
                    id="1",
                    type="gvadetect",
                    data={"model": "yolo", "device": "GPU", "threshold": "0.5"},
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        original_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(
                    id="1",
                    type="gvadetect",
                    data={"model": "yolo", "device": "GPU", "threshold": "0.5"},
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        modified_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={
                        "kind": InputKind.CAMERA,
                        "source": "rtsp://10.91.106.248:8554/cam",
                    },
                ),  # Changed input source to RTSP camera
                Node(
                    id="1",
                    type="gvadetect",
                    data={"model": "yolo", "device": "GPU", "threshold": "0.5"},
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        modified_pipeline_graph=Graph(
            nodes=[
                Node(
                    id="0",
                    type="rtspsrc",
                    data={"location": "rtsp://10.91.106.248:8554/cam"},
                ),  # Changed input source to RTSP camera
                Node(
                    id="1",
                    type="gvadetect",
                    data={"model": "yolo", "device": "GPU", "threshold": "0.5"},
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
    ),
    # Test case: Change input source from USB camera to RTSP camera
    GraphTestCase(
        pipeline_description="test_change_input_source_usb_to_rtsp_camera",
        original_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="v4l2src", data={"device": "/dev/video0"}),
                Node(
                    id="1",
                    type="gvadetect",
                    data={"model": "yolo", "device": "GPU", "threshold": "0.5"},
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        original_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.CAMERA, "source": "/dev/video0"},
                ),
                Node(
                    id="1",
                    type="gvadetect",
                    data={"model": "yolo", "device": "GPU", "threshold": "0.5"},
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        modified_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={
                        "kind": InputKind.CAMERA,
                        "source": "rtsp://10.91.106.248:8554/cam",
                    },
                ),  # Changed input source to RTSP camera
                Node(
                    id="1",
                    type="gvadetect",
                    data={"model": "yolo", "device": "GPU", "threshold": "0.5"},
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        modified_pipeline_graph=Graph(
            nodes=[
                Node(
                    id="0",
                    type="rtspsrc",
                    data={"location": "rtsp://10.91.106.248:8554/cam"},
                ),  # Changed input source to RTSP camera
                Node(
                    id="1",
                    type="gvadetect",
                    data={"model": "yolo", "device": "GPU", "threshold": "0.5"},
                ),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
    ),
]


# Negative test cases for apply_simple_view_changes
# These test cases verify that unsupported operations raise appropriate errors
@dataclass
class NegativeGraphTestCase:
    test_name: str
    original_pipeline_graph: Graph
    original_pipeline_graph_simple: Graph
    modified_pipeline_graph_simple: Graph
    expected_error_message: str


apply_simple_view_changes_negative_test_cases = [
    # Test case: Add new edge
    NegativeGraphTestCase(
        test_name="test_add_edge",
        original_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="queue", data={}),
                Node(id="2", type="gvadetect", data={"model": "yolo"}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        ),
        original_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="2", type="gvadetect", data={"model": "yolo"}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="2"),
                Edge(id="1", source="2", target="3"),
            ],
        ),
        modified_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="2", type="gvadetect", data={"model": "yolo"}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="2"),
                Edge(id="1", source="2", target="3"),
                Edge(id="2", source="0", target="3"),  # New edge added
            ],
        ),
        expected_error_message="Edge additions are not supported in simple view",
    ),
    # Test case: Remove edge
    NegativeGraphTestCase(
        test_name="test_remove_edge",
        original_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        original_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        modified_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                # Edge from 1 to 2 removed
            ],
        ),
        expected_error_message="Edge removals are not supported in simple view",
    ),
    # Test case: Modify edge source
    NegativeGraphTestCase(
        test_name="test_modify_edge_source",
        original_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="gvaclassify", data={"model": "resnet"}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        ),
        original_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="gvaclassify", data={"model": "resnet"}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        ),
        modified_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="gvaclassify", data={"model": "resnet"}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="0", target="2"),  # Changed source from 1 to 0
                Edge(id="2", source="2", target="3"),
            ],
        ),
        expected_error_message="Edge modifications are not supported in simple view",
    ),
    # Test case: Modify edge target
    NegativeGraphTestCase(
        test_name="test_modify_edge_target",
        original_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="gvaclassify", data={"model": "resnet"}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        ),
        original_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="gvaclassify", data={"model": "resnet"}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        ),
        modified_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="gvaclassify", data={"model": "resnet"}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="3"),  # Changed target from 2 to 3
                Edge(id="2", source="2", target="3"),
            ],
        ),
        expected_error_message="Edge modifications are not supported in simple view",
    ),
    # Test case: Add new node
    NegativeGraphTestCase(
        test_name="test_add_node",
        original_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        original_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        modified_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="fakesink", data={}),
                Node(id="3", type="gvatrack", data={}),  # New node added
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        expected_error_message="Node additions are not supported in simple view",
    ),
    # Test case: Remove node
    NegativeGraphTestCase(
        test_name="test_remove_node",
        original_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="gvatrack", data={}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        ),
        original_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="gvatrack", data={}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        ),
        modified_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                # Node id="2" removed
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="3"),
            ],
        ),
        expected_error_message="Node removals are not supported in simple view",
    ),
    # Test case: Change node type
    NegativeGraphTestCase(
        test_name="test_change_node_type",
        original_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        original_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        modified_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(
                    id="1", type="gvaclassify", data={"model": "yolo"}
                ),  # Changed type from gvadetect to gvaclassify
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        expected_error_message="Node type changes are not supported in simple view",
    ),
    # Test case: Multiple edges added
    NegativeGraphTestCase(
        test_name="test_multiple_edges_added",
        original_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="gvatrack", data={}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        ),
        original_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="gvatrack", data={}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        ),
        modified_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="gvatrack", data={}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="0", target="2"),  # Added edge
                Edge(id="4", source="1", target="3"),  # Added edge
            ],
        ),
        expected_error_message="Edge additions are not supported in simple view",
    ),
    # Test case: Multiple nodes removed
    NegativeGraphTestCase(
        test_name="test_multiple_nodes_removed",
        original_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="gvatrack", data={}),
                Node(id="3", type="gvaclassify", data={"model": "resnet"}),
                Node(id="4", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
            ],
        ),
        original_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="gvatrack", data={}),
                Node(id="3", type="gvaclassify", data={"model": "resnet"}),
                Node(id="4", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
            ],
        ),
        modified_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                # Nodes 2, 3 removed
                Node(id="4", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="4"),
            ],
        ),
        expected_error_message="Node removals are not supported in simple view",
    ),
    # Test case: Invalid kind raises error
    NegativeGraphTestCase(
        test_name="test_invalid_kind_in_source_node",
        original_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        original_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        modified_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": "invalid", "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        expected_error_message="Unsupported source kind",
    ),
    # Test case: Source must have both 'kind' and 'source' attributes
    NegativeGraphTestCase(
        test_name="test_missing_source_attribute_in_source_node",
        original_pipeline_graph=Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        original_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        modified_pipeline_graph_simple=Graph(
            nodes=[
                Node(
                    id="0", type="source", data={"kind": InputKind.CAMERA, "source": ""}
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        ),
        expected_error_message="Node 0 of type 'source' must have both 'kind' and 'source' attributes. ",
    ),
]


class TestToFromDict(unittest.TestCase):
    def test_to_from_dict(self):
        self.maxDiff = None

        for tc in parse_test_cases + unsorted_nodes_edges:
            d = tc.pipeline_graph.to_dict()
            dc = Graph.from_dict(d)

            self.assertEqual(len(dc.nodes), len(tc.pipeline_graph.nodes))
            for actual, expected in zip(dc.nodes, tc.pipeline_graph.nodes):
                self.assertEqual(actual.id, expected.id)
                self.assertEqual(actual.type, expected.type)
                self.assertDictEqual(actual.data, expected.data)

            self.assertEqual(len(dc.edges), len(tc.pipeline_graph.edges))
            for actual, expected in zip(dc.edges, tc.pipeline_graph.edges):
                self.assertEqual(actual.id, expected.id)
                self.assertEqual(actual.source, expected.source)
                self.assertEqual(actual.target, expected.target)


class TestGraphToDescription(unittest.TestCase):
    def test_blank_properties_are_not_serialized(self):
        graph = Graph(
            nodes=[
                Node(id="0", type="fakesrc", data={"name": "", "num-buffers": "0"}),
                Node(
                    id="1",
                    type="video/x-raw",
                    data={"__node_kind": "caps", "format": "", "width": "1280"},
                ),
                Node(id="2", type="fakesink", data={"sync": "false"}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )
        self.assertEqual(
            graph.to_pipeline_description(),
            "fakesrc num-buffers=0 ! video/x-raw,width=1280 ! fakesink sync=false",
        )
        self.assertEqual(graph.nodes[0].data["name"], "")

    @patch("graph.SupportedModelsManager")
    @patch("graph.VideosManager")
    def test_graph_to_description(self, mock_videos_cls, mock_models_cls):
        mock_videos_cls.return_value = mock_videos_manager_instance
        mock_models_cls.return_value = mock_models_manager_instance

        self.maxDiff = None

        for tc in parse_test_cases + unsorted_nodes_edges:
            actual = tc.pipeline_graph.to_pipeline_description()
            self.assertEqual(actual, tc.pipeline_description)


class TestDescriptionToGraph(unittest.TestCase):
    @patch("graph.SupportedModelsManager")
    @patch("graph.VideosManager")
    def test_description_to_graph(self, mock_videos_cls, mock_models_cls):
        mock_videos_cls.return_value = mock_videos_manager_instance
        mock_models_cls.return_value = mock_models_manager_instance

        self.maxDiff = None

        for tc in parse_test_cases:
            actual = Graph.from_pipeline_description(tc.pipeline_description)

            self.assertEqual(len(actual.nodes), len(tc.pipeline_graph.nodes))
            for i in range(len(actual.nodes)):
                actual_node = actual.nodes[i]
                expected_node = tc.pipeline_graph.nodes[i]

                self.assertEqual(actual_node.id, expected_node.id)
                self.assertEqual(actual_node.type, expected_node.type)
                self.assertDictEqual(actual_node.data, expected_node.data)

            self.assertEqual(len(actual.edges), len(tc.pipeline_graph.edges))
            for i in range(len(actual.edges)):
                self.assertEqual(actual.edges[i], tc.pipeline_graph.edges[i])


class TestParseDescription(unittest.TestCase):
    def test_empty_pipeline(self):
        pipeline = ""
        result = Graph.from_pipeline_description(pipeline)

        self.assertEqual(len(result.nodes), 0)
        self.assertEqual(len(result.edges), 0)

    def test_single_element(self):
        pipeline = "filesrc"
        result = Graph.from_pipeline_description(pipeline)

        self.assertEqual(len(result.nodes), 1)
        self.assertEqual(result.nodes[0].type, "filesrc")
        self.assertEqual(len(result.edges), 0)

    def test_caps_filter(self):
        pipeline = "filesrc ! video/x-raw(memory:VAMemory) ! filesink"
        result = Graph.from_pipeline_description(pipeline)

        self.assertEqual(len(result.nodes), 3)
        self.assertTrue(
            any(n.type == "video/x-raw(memory:VAMemory)" for n in result.nodes)
        )

    def test_node_ids_are_sequential(self):
        pipeline = "filesrc ! queue ! filesink"
        result = Graph.from_pipeline_description(pipeline)

        self.assertEqual(result.nodes[0].id, "0")
        self.assertEqual(result.nodes[1].id, "1")
        self.assertEqual(result.nodes[2].id, "2")

    def test_edge_ids_are_sequential(self):
        pipeline = "filesrc ! queue ! filesink"
        result = Graph.from_pipeline_description(pipeline)

        self.assertEqual(result.edges[0].id, "0")
        self.assertEqual(result.edges[1].id, "1")

    def test_edge_ids_unique_for_consecutive_caps_nodes(self):
        """
        When multiple caps segments appear in sequence, edge IDs must remain
        unique across all edges in the graph.

        Example:
            filesrc ! video/x-raw,width=320,height=240 ! video/x-raw,format=NV12 ! fakesink
        """
        pipeline = (
            "filesrc ! "
            "video/x-raw,width=320,height=240 ! "
            "video/x-raw,format=NV12 ! "
            "fakesink"
        )
        result = Graph.from_pipeline_description(pipeline)

        # We expect 4 nodes: filesrc, caps1, caps2, fakesink
        self.assertEqual(len(result.nodes), 4)
        # And 3 edges: 0->1, 1->2, 2->3
        self.assertEqual(len(result.edges), 3)

        # Edge IDs must be unique strings
        edge_ids = [e.id for e in result.edges]
        self.assertEqual(len(edge_ids), len(set(edge_ids)))

        # Sanity-check the connectivity: ids should form a simple chain.
        sources_targets = [(e.source, e.target) for e in result.edges]
        self.assertIn(("0", "1"), sources_targets)
        self.assertIn(("1", "2"), sources_targets)
        self.assertIn(("2", "3"), sources_targets)

    def test_edge_ids_unique_with_single_caps_segment(self):
        """
        Basic sanity check that even with a single caps segment the edge IDs
        remain unique and correctly represent the chain.
        """
        pipeline = "filesrc ! video/x-raw,width=320,height=240 ! fakesink"
        result = Graph.from_pipeline_description(pipeline)

        # filesrc, caps, fakesink
        self.assertEqual(len(result.nodes), 3)
        self.assertEqual(len(result.edges), 2)

        edge_ids = [e.id for e in result.edges]
        self.assertEqual(len(edge_ids), len(set(edge_ids)))

        sources_targets = [(e.source, e.target) for e in result.edges]
        self.assertIn(("0", "1"), sources_targets)
        self.assertIn(("1", "2"), sources_targets)

    def test_tee_end_without_tee_element_raises_error_for_regular_node(self):
        """
        Using a tee endpoint (e.g. 't.') without a corresponding tee element
        should raise a clear ValueError instead of an IndexError.

        This test covers the case where TEE_END is followed by a regular
        element segment.
        """
        # There is no 'tee name=t0' element, but 't0.' is used.
        pipeline = "filesrc ! t0. ! queue ! fakesink"

        with self.assertRaises(ValueError) as cm:
            Graph.from_pipeline_description(pipeline)

        self.assertIn("TEE_END without corresponding tee element", str(cm.exception))

    def test_tee_end_without_tee_element_raises_error_for_caps_node(self):
        """
        Using a tee endpoint (e.g. 't.') without a corresponding tee element
        should also raise a clear ValueError when the next segment is a caps
        node.
        """
        pipeline = "filesrc ! t0. ! video/x-raw,width=320,height=240 ! fakesink"

        with self.assertRaises(ValueError) as cm:
            Graph.from_pipeline_description(pipeline)

        self.assertIn("TEE_END without corresponding tee element", str(cm.exception))


class TestNegativeCases(unittest.TestCase):
    @patch("graph.VideosManager")
    def test_circular_graph_raises_error(self, mock_videos_cls):
        """Test that a circular graph is detected and raises an error."""
        mock_videos_cls.return_value = mock_videos_manager_instance

        # Create a circular graph: node 0 -> node 1 -> node 2 -> node 0
        circular_graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="queue", data={}),
                Node(id="2", type="filesink", data={"location": "output.mp4"}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="0"),  # Creates circular reference
            ],
        )

        with self.assertRaises(ValueError) as cm:
            circular_graph.to_pipeline_description()
        self.assertIn("circular graph", str(cm.exception))

    def test_graph_with_no_start_nodes_raises_error(self):
        """Test that a graph where all nodes are targets raises an error."""
        # All nodes are targets (no start nodes)
        no_start_graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={}),
                Node(id="1", type="queue", data={}),
            ],
            edges=[
                Edge(id="0", source="2", target="0"),  # References non-existent node
                Edge(id="1", source="2", target="1"),  # References non-existent node
            ],
        )

        with self.assertRaises(ValueError) as cm:
            no_start_graph.to_pipeline_description()
        self.assertIn("no start nodes", str(cm.exception))

    def test_empty_graph_raises_error(self):
        """Test that an empty graph raises an error."""
        empty_graph = Graph(nodes=[], edges=[])
        with self.assertRaises(ValueError) as cm:
            empty_graph.to_pipeline_description()
        self.assertIn("Empty graph", str(cm.exception))

    def test_camera_source_requires_decodebin3_to_follow(self):
        """Test that a camera source requires a decodebin3 element to follow it."""
        test_cases = [
            ("v4l2src", {"device": "/dev/video0"}),
            ("rtspsrc", {"location": "rtsp://example.com/stream"}),
            ("aravissrc", {"camera-name": "12345678"}),
        ]

        for source_type, source_data in test_cases:
            with self.subTest(source_type=source_type):
                graph = Graph(
                    nodes=[
                        Node(id="0", type=source_type, data=source_data),
                        Node(id="1", type="videoconvert", data={}),
                        Node(id="2", type="fakesink", data={}),
                    ],
                    edges=[
                        Edge(id="0", source="0", target="1"),
                        Edge(id="1", source="1", target="2"),
                    ],
                )

                with self.assertRaises(ValueError) as cm:
                    graph.validate_camera_sources_followed_by_decodebin3()
                self.assertIn(
                    f"Camera source '{source_type}' requires a decodebin3 element to follow it, but found 'videoconvert' instead",
                    str(cm.exception),
                )


class TestValidateInferenceDevicesShareVaDisplay(unittest.TestCase):
    """Test cases for Graph.validate_inference_devices_share_va_display method."""

    @staticmethod
    def _graph(detect_device, detect_backend, classify_device, classify_backend):
        return Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="decodebin3", data={}),
                Node(
                    id="2",
                    type="gvadetect",
                    data={
                        "model": "d.xml",
                        "device": detect_device,
                        "pre-process-backend": detect_backend,
                    },
                ),
                Node(
                    id="3",
                    type="gvaclassify",
                    data={
                        "model": "c.xml",
                        "device": classify_device,
                        "pre-process-backend": classify_backend,
                    },
                ),
                Node(id="4", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
            ],
        )

    def test_same_indexed_gpu_is_allowed(self):
        graph = self._graph(
            "GPU.1", "va-surface-sharing", "GPU.1", "va-surface-sharing"
        )
        graph.validate_inference_devices_share_va_display()

    def test_default_gpu_with_npu_is_allowed(self):
        """NPU pins renderD128, which is what a bare GPU pipeline decodes into."""
        graph = self._graph("GPU", "va-surface-sharing", "NPU", "va")
        graph.validate_inference_devices_share_va_display()

    def test_bare_gpu_adopts_upstream_display(self):
        """A bare GPU element reuses the upstream display, so it fits any render node."""
        graph = self._graph("GPU.1", "va-surface-sharing", "GPU", "va-surface-sharing")
        graph.validate_inference_devices_share_va_display()

    def test_two_different_indexed_gpus_are_rejected(self):
        graph = self._graph(
            "GPU.1", "va-surface-sharing", "GPU.2", "va-surface-sharing"
        )

        with self.assertRaises(ValueError) as cm:
            graph.validate_inference_devices_share_va_display()
        message = str(cm.exception)
        self.assertIn("gvaclassify", message)
        self.assertIn("renderD129", message)
        self.assertIn("renderD130", message)

    def test_indexed_gpu_with_npu_is_rejected(self):
        graph = self._graph("GPU.1", "va-surface-sharing", "NPU", "va")

        with self.assertRaises(ValueError) as cm:
            graph.validate_inference_devices_share_va_display()
        message = str(cm.exception)
        self.assertIn("NPU", message)
        self.assertIn("renderD128", message)

    def test_cpu_pipeline_is_not_checked(self):
        """A CPU-decoded pipeline carries system memory, so there is no display to share."""
        graph = self._graph("CPU", "opencv", "NPU", "va")
        graph.validate_inference_devices_share_va_display()

    def test_non_va_backend_is_ignored(self):
        """An element that never touches a VA display cannot mismatch."""
        graph = self._graph("GPU.1", "va-surface-sharing", "CPU", "opencv")
        graph.validate_inference_devices_share_va_display()


class TestGetRecommendedEncoderDevice(unittest.TestCase):
    """Test cases for Graph.get_recommended_encoder_device method."""

    def test_gpu_encoder_for_decodebin3_va_caps_property(self):
        for caps in ('"video/x-raw(memory:VAMemory)"', "video/x-raw(memory:VAMemory)"):
            for sink_type in ("fakesink", "filesink"):
                with self.subTest(caps=caps, sink_type=sink_type):
                    graph = Graph(
                        nodes=[
                            Node(id="0", type="decodebin3", data={"caps": caps}),
                            Node(
                                id="1",
                                type=sink_type,
                                data={"name": "default_output_sink"},
                            ),
                        ],
                        edges=[Edge(id="0", source="0", target="1")],
                    )
                    self.assertEqual(
                        graph.get_recommended_encoder_device(), ENCODER_DEVICE_GPU
                    )

    def test_downstream_system_memory_overrides_decodebin3_va_caps(self):
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="decodebin3",
                    data={"caps": '"video/x-raw(memory:VAMemory)"'},
                ),
                Node(id="1", type="video/x-raw", data={"__node_kind": "caps"}),
                Node(id="2", type="fakesink", data={"name": "default_output_sink"}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )
        self.assertEqual(graph.get_recommended_encoder_device(), ENCODER_DEVICE_CPU)

    def test_gpu_encoder_for_va_memory_caps(self):
        """Test that GPU encoder is recommended when video/x-raw(memory:VAMemory) is found."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="decodebin3", data={}),
                Node(
                    id="2",
                    type="video/x-raw(memory:VAMemory)",
                    data={"__node_kind": "caps"},
                ),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        )

        self.assertEqual(graph.get_recommended_encoder_device(), ENCODER_DEVICE_GPU)

    def test_cpu_encoder_for_standard_video_raw(self):
        """Test that CPU encoder is recommended for standard video/x-raw caps."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="decodebin3", data={}),
                Node(
                    id="2",
                    type="video/x-raw",
                    data={"__node_kind": "caps", "width": "640", "height": "480"},
                ),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        )

        self.assertEqual(graph.get_recommended_encoder_device(), ENCODER_DEVICE_CPU)

    def test_cpu_encoder_when_no_video_raw_caps(self):
        """Test that CPU encoder is recommended when no video/x-raw caps exist."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="queue", data={}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        )

        self.assertEqual(graph.get_recommended_encoder_device(), ENCODER_DEVICE_CPU)

    def test_uses_last_video_raw_caps_when_multiple_exist(self):
        """Test that the method uses the last video/x-raw caps in the pipeline."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(
                    id="1",
                    type="video/x-raw",
                    data={"__node_kind": "caps", "width": "640"},
                ),
                Node(id="2", type="queue", data={}),
                Node(
                    id="3",
                    type="video/x-raw(memory:VAMemory)",
                    data={"__node_kind": "caps"},
                ),
                Node(id="4", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
            ],
        )

        # Should return GPU because the last video/x-raw has VAMemory
        self.assertEqual(graph.get_recommended_encoder_device(), ENCODER_DEVICE_GPU)

    def test_iterates_backwards_through_nodes(self):
        """Test that the method iterates backwards (uses last occurrence, not first)."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(
                    id="1",
                    type="video/x-raw(memory:VAMemory)",
                    data={"__node_kind": "caps"},
                ),
                Node(id="2", type="queue", data={}),
                Node(
                    id="3", type="video/x-raw", data={"__node_kind": "caps"}
                ),  # Last one, no VAMemory
                Node(id="4", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
            ],
        )

        # Should return CPU because iterating backwards finds node 3 first (no VAMemory)
        self.assertEqual(graph.get_recommended_encoder_device(), ENCODER_DEVICE_CPU)

    def test_ignores_sysmem_caps_on_other_tee_branch(self):
        """Caps on a non-main tee branch must not override the main output path."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(
                    id="1",
                    type="video/x-raw(memory:VAMemory)",
                    data={"__node_kind": "caps"},
                ),
                Node(id="2", type="tee", data={"name": "t"}),
                Node(id="3", type="queue", data={}),
                Node(id="4", type="fakesink", data={"name": "default_output_sink"}),
                Node(id="5", type="vapostproc", data={}),
                Node(
                    id="6",
                    type="video/x-raw",
                    data={"__node_kind": "caps", "width": "796"},
                ),
                Node(id="7", type="jpegenc", data={}),
                Node(id="8", type="multifilesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="2", target="5"),
                Edge(id="5", source="5", target="6"),
                Edge(id="6", source="6", target="7"),
                Edge(id="7", source="7", target="8"),
            ],
        )

        self.assertEqual(graph.get_recommended_encoder_device(), ENCODER_DEVICE_GPU)

    def test_empty_graph(self):
        """Test that CPU encoder is recommended for an empty graph."""
        graph = Graph(nodes=[], edges=[])

        self.assertEqual(graph.get_recommended_encoder_device(), ENCODER_DEVICE_CPU)


class TestToSimpleView(unittest.TestCase):
    """
    Test the to_simple_view method which generates simplified graphs
    by filtering out technical elements and reconnecting visible nodes.
    """

    @patch("graph.SIMPLE_VIEW_INVISIBLE_ELEMENTS", "")
    @patch("graph._COMPILED_INVISIBLE_PATTERNS", [])
    def test_simple_view_generation(self):
        """
        Test that to_simple_view() generates the expected simplified graphs.

        This test verifies that:
        - Only elements matching the visible patterns (*src, urisourcebin, gva*, *sink) are kept
        - Hidden technical elements (queue, tee, capsfilter, etc.) are removed
        - Caps nodes are always hidden regardless of type
        - Edges are properly reconnected through hidden nodes
        - Node IDs of visible elements are preserved
        - Edge IDs are regenerated sequentially
        """
        self.maxDiff = None

        for tc in parse_test_cases + unsorted_nodes_edges:
            with self.subTest(pipeline=tc.pipeline_description[:200] + "..."):
                actual_simple = tc.pipeline_graph.to_simple_view()

                # Check that the number of nodes matches expected
                self.assertEqual(
                    len(actual_simple.nodes),
                    len(tc.pipeline_graph_simple.nodes),
                    f"Number of nodes mismatch for: {tc.pipeline_description[:200]}...",
                )

                # Check each node matches expected (preserving order)
                for i, (actual_node, expected_node) in enumerate(
                    zip(actual_simple.nodes, tc.pipeline_graph_simple.nodes)
                ):
                    self.assertEqual(
                        actual_node.id,
                        expected_node.id,
                        f"Node {i} ID mismatch: expected {expected_node.id}, got {actual_node.id}",
                    )
                    self.assertEqual(
                        actual_node.type,
                        expected_node.type,
                        f"Node {i} type mismatch: expected {expected_node.type}, got {actual_node.type}",
                    )
                    self.assertDictEqual(
                        actual_node.data, expected_node.data, f"Node {i} data mismatch"
                    )

                # Check that the number of edges matches expected
                self.assertEqual(
                    len(actual_simple.edges),
                    len(tc.pipeline_graph_simple.edges),
                    f"Number of edges mismatch for: {tc.pipeline_description[:200]}...",
                )

                # Check each edge matches expected (preserving connectivity)
                for i, (actual_edge, expected_edge) in enumerate(
                    zip(actual_simple.edges, tc.pipeline_graph_simple.edges)
                ):
                    self.assertEqual(
                        actual_edge.source,
                        expected_edge.source,
                        f"Edge {i} source mismatch: expected {expected_edge.source}, got {actual_edge.source}",
                    )
                    self.assertEqual(
                        actual_edge.target,
                        expected_edge.target,
                        f"Edge {i} target mismatch: expected {expected_edge.target}, got {actual_edge.target}",
                    )
                    # Edge IDs should be regenerated sequentially
                    self.assertEqual(
                        actual_edge.id,
                        str(i),
                        f"Edge {i} ID should be sequential: expected {str(i)}, got {actual_edge.id}",
                    )

    def test_simple_view_includes_videoscale(self):
        """Test that videoscale is retained as a user-facing simple-view step."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="videoscale", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        simple_view = graph.to_simple_view()

        self.assertEqual(
            [node.type for node in simple_view.nodes],
            ["source", "videoscale", "fakesink"],
        )
        self.assertEqual(
            [(edge.source, edge.target) for edge in simple_view.edges],
            [("0", "1"), ("1", "2")],
        )

    @patch("graph.SIMPLE_VIEW_INVISIBLE_ELEMENTS", "gvafpscounter,gvametapublish")
    def test_simple_view_with_invisible_elements(self):
        """
        Test that SIMPLE_VIEW_INVISIBLE_ELEMENTS excludes specified elements.

        This test verifies that:
        - Elements matching invisible patterns are excluded even if they match visible patterns
        - Other visible elements (like gvametaconvert, gvadetect) remain visible
        - Edges are properly reconnected through the newly hidden nodes
        """
        # Compile the test-specific invisible patterns
        test_invisible_patterns = [
            re.compile("^gvafpscounter$"),
            re.compile("^gvametapublish$"),
        ]

        # Create a graph with gvafpscounter and gvametapublish that should be hidden
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="queue", data={}),
                Node(id="2", type="gvadetect", data={"model": "yolo"}),
                Node(id="3", type="gvafpscounter", data={"starting-frame": "500"}),
                Node(id="4", type="gvametaconvert", data={"format": "json"}),
                Node(id="5", type="gvametapublish", data={"method": "file"}),
                Node(id="6", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="5", target="6"),
            ],
        )

        with patch("graph._COMPILED_INVISIBLE_PATTERNS", test_invisible_patterns):
            simple_view = graph.to_simple_view()

            # Expected: source, gvadetect, gvametaconvert, fakesink
            # gvafpscounter and gvametapublish should be excluded
            expected_node_types = ["source", "gvadetect", "gvametaconvert", "fakesink"]
            actual_node_types = [node.type for node in simple_view.nodes]

            self.assertEqual(actual_node_types, expected_node_types)

            # Check edges are properly reconnected
            self.assertEqual(len(simple_view.edges), 3)
            # filesrc -> gvadetect
            self.assertEqual(simple_view.edges[0].source, "0")
            self.assertEqual(simple_view.edges[0].target, "2")
            # gvadetect -> gvametaconvert
            self.assertEqual(simple_view.edges[1].source, "2")
            self.assertEqual(simple_view.edges[1].target, "4")
            # gvametaconvert -> fakesink
            self.assertEqual(simple_view.edges[2].source, "4")
            self.assertEqual(simple_view.edges[2].target, "6")

    def test_simple_view_invisible_wildcard_pattern(self):
        """
        Test that wildcard patterns work in SIMPLE_VIEW_INVISIBLE_ELEMENTS.

        This test verifies that a wildcard pattern like 'gva*' excludes all gva elements.
        """
        # Compile wildcard pattern: gva*
        test_invisible_patterns = [re.compile("^gva.*$")]

        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="1", type="gvadetect", data={"model": "yolo"}),
                Node(id="2", type="gvametaconvert", data={}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        )

        with patch("graph._COMPILED_INVISIBLE_PATTERNS", test_invisible_patterns):
            simple_view = graph.to_simple_view()

            # All gva* elements should be hidden
            expected_node_types = ["source", "fakesink"]
            actual_node_types = [node.type for node in simple_view.nodes]

            self.assertEqual(actual_node_types, expected_node_types)

            # Direct edge from filesrc to fakesink
            self.assertEqual(len(simple_view.edges), 1)
            self.assertEqual(simple_view.edges[0].source, "0")
            self.assertEqual(simple_view.edges[0].target, "3")

    @patch("graph._COMPILED_INVISIBLE_PATTERNS", [])
    def test_simple_view_empty_invisible_elements(self):
        """
        Test that empty SIMPLE_VIEW_INVISIBLE_ELEMENTS does not exclude anything.
        """
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="gvafpscounter", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        simple_view = graph.to_simple_view()

        # gvafpscounter should be visible (matches gva* pattern, no exclusion)
        # filesrc is converted to generic source
        expected_node_types = ["source", "gvafpscounter", "fakesink"]
        actual_node_types = [node.type for node in simple_view.nodes]

        self.assertEqual(actual_node_types, expected_node_types)

    @patch("graph.SIMPLE_VIEW_INVISIBLE_ELEMENTS", "gvafpscounter")
    def test_simple_view_invisible_single_element(self):
        """
        Test exclusion of a single specific element type.
        """
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="gvafpscounter", data={}),
                Node(id="2", type="gvadetect", data={}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        )

        simple_view = graph.to_simple_view()

        # Only gvafpscounter should be hidden, gvadetect should remain
        # filesrc is converted to generic source
        expected_node_types = ["source", "gvadetect", "fakesink"]
        actual_node_types = [node.type for node in simple_view.nodes]

        self.assertEqual(actual_node_types, expected_node_types)


class TestApplySimpleViewChanges(unittest.TestCase):
    """
    Test the apply_simple_view_changes method which merges property changes
    from the simple view back into the advanced view.
    """

    def test_positive_cases(self):
        """
        Test successful application of property changes from simple view to advanced view.

        This test verifies that:
        - Property modifications in simple view are correctly applied to advanced view
        - Hidden nodes in advanced view remain unchanged
        - Node IDs and structure are preserved
        - Multiple property changes work correctly
        - Adding and removing properties works
        """
        self.maxDiff = None

        for tc in apply_simple_view_changes_positive_test_cases:
            with self.subTest(test=tc.pipeline_description):
                result = Graph.apply_simple_view_changes(
                    modified_simple=tc.modified_pipeline_graph_simple,
                    original_simple=tc.original_pipeline_graph_simple,
                    original_advanced=tc.original_pipeline_graph,
                )

                # Verify that the result matches the expected graph
                self.assertEqual(
                    len(result.nodes), len(tc.modified_pipeline_graph.nodes)
                )

                # Check each node
                for i, (actual_node, expected_node) in enumerate(
                    zip(result.nodes, tc.modified_pipeline_graph.nodes)
                ):
                    self.assertEqual(
                        actual_node.id,
                        expected_node.id,
                        f"Node {i} ID mismatch: expected {expected_node.id}, got {actual_node.id}",
                    )
                    self.assertEqual(
                        actual_node.type,
                        expected_node.type,
                        f"Node {i} type mismatch: expected {expected_node.type}, got {actual_node.type}",
                    )
                    self.assertDictEqual(
                        actual_node.data,
                        expected_node.data,
                        f"Node {i} data mismatch: expected {expected_node.data}, got {actual_node.data}",
                    )

                # Verify edges remain unchanged
                self.assertEqual(
                    len(result.edges), len(tc.modified_pipeline_graph.edges)
                )
                for i, (actual_edge, expected_edge) in enumerate(
                    zip(result.edges, tc.modified_pipeline_graph.edges)
                ):
                    self.assertEqual(actual_edge.id, expected_edge.id)
                    self.assertEqual(actual_edge.source, expected_edge.source)
                    self.assertEqual(actual_edge.target, expected_edge.target)

    def test_negative_cases(self):
        """
        Test that unsupported operations raise appropriate ValueError exceptions.

        This test verifies that:
        - Adding edges raises ValueError with clear message
        - Removing edges raises ValueError with clear message
        - Modifying edge source/target raises ValueError with clear message
        - Adding nodes raises ValueError with clear message
        - Removing nodes raises ValueError with clear message
        - Changing node type raises ValueError with clear message
        - Error messages contain specific details about what changed
        """
        self.maxDiff = None

        for tc in apply_simple_view_changes_negative_test_cases:
            with self.subTest(test=tc.test_name):
                with self.assertRaises(ValueError) as cm:
                    Graph.apply_simple_view_changes(
                        modified_simple=tc.modified_pipeline_graph_simple,
                        original_simple=tc.original_pipeline_graph_simple,
                        original_advanced=tc.original_pipeline_graph,
                    )

                # Verify error message contains expected text
                self.assertIn(
                    tc.expected_error_message,
                    str(cm.exception),
                    f"Error message should contain '{tc.expected_error_message}', but got: {str(cm.exception)}",
                )

    def test_does_not_modify_input_graphs(self):
        """
        Test that apply_simple_view_changes does not modify the input graphs.

        This ensures that the method creates a deep copy and works on that copy,
        leaving the original graphs unchanged.
        """
        # Create test graphs
        original_advanced = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="queue", data={}),
                Node(id="2", type="gvadetect", data={"model": "yolo", "device": "GPU"}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        )

        original_simple = Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(id="2", type="gvadetect", data={"model": "yolo", "device": "GPU"}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="2"),
                Edge(id="1", source="2", target="3"),
            ],
        )

        modified_simple = Graph(
            nodes=[
                Node(
                    id="0",
                    type="source",
                    data={"kind": InputKind.VIDEO, "source": "test.mp4"},
                ),
                Node(
                    id="2", type="gvadetect", data={"model": "yolo", "device": "CPU"}
                ),  # Changed
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="2"),
                Edge(id="1", source="2", target="3"),
            ],
        )

        # Store original values for comparison
        original_advanced_node_2_device = original_advanced.nodes[2].data["device"]

        # Apply changes
        result = Graph.apply_simple_view_changes(
            modified_simple=modified_simple,
            original_simple=original_simple,
            original_advanced=original_advanced,
        )

        # Verify original_advanced was not modified
        self.assertEqual(
            original_advanced.nodes[2].data["device"],
            original_advanced_node_2_device,
            "Original advanced graph should not be modified",
        )

        # Verify result has the changed value
        self.assertEqual(
            result.nodes[2].data["device"],
            "CPU",
            "Result graph should have the modified value",
        )


class TestApplyLoopingModifications(unittest.TestCase):
    """Test cases for Graph.apply_looping_modifications method."""

    @patch("os.path.isfile", return_value=True)
    @patch("graph.VideosManager")
    def test_filesrc_replaced_with_multifilesrc(self, mock_videos_cls, mock_isfile):
        """Test that filesrc is replaced with multifilesrc loop=true."""
        mock_videos_instance = MagicMock()
        mock_videos_instance.get_ts_path.return_value = "/videos/input/video.ts"
        mock_videos_cls.return_value = mock_videos_instance

        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.mp4"}),
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        result = graph.apply_looping_modifications()

        # Check filesrc is replaced with multifilesrc
        self.assertEqual(result.nodes[0].type, "multifilesrc")
        self.assertEqual(result.nodes[0].data["loop"], "true")
        # Location should be just filename (basename of ts_path)
        self.assertEqual(result.nodes[0].data["location"], "video.ts")

    @patch("os.path.isfile", return_value=True)
    @patch("graph.VideosManager")
    def test_qtdemux_replaced_with_tsdemux(self, mock_videos_cls, mock_isfile):
        """Test that qtdemux is replaced with tsdemux."""
        mock_videos_instance = MagicMock()
        mock_videos_instance.get_ts_path.return_value = "/videos/input/video.ts"
        mock_videos_cls.return_value = mock_videos_instance

        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.mp4"}),
                Node(id="1", type="qtdemux", data={}),
                Node(id="2", type="h264parse", data={}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        )

        result = graph.apply_looping_modifications()

        self.assertEqual(result.nodes[1].type, "tsdemux")

    @patch("os.path.isfile", return_value=True)
    @patch("graph.VideosManager")
    def test_matroskademux_replaced_with_tsdemux(self, mock_videos_cls, mock_isfile):
        """Test that matroskademux is replaced with tsdemux."""
        mock_videos_instance = MagicMock()
        mock_videos_instance.get_ts_path.return_value = "/videos/input/video.ts"
        mock_videos_cls.return_value = mock_videos_instance

        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.mkv"}),
                Node(id="1", type="matroskademux", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        result = graph.apply_looping_modifications()

        self.assertEqual(result.nodes[1].type, "tsdemux")

    @patch("os.path.isfile", return_value=True)
    @patch("graph.VideosManager")
    def test_avidemux_replaced_with_tsdemux(self, mock_videos_cls, mock_isfile):
        """Test that avidemux is replaced with tsdemux."""
        mock_videos_instance = MagicMock()
        mock_videos_instance.get_ts_path.return_value = "/videos/input/video.ts"
        mock_videos_cls.return_value = mock_videos_instance

        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.avi"}),
                Node(id="1", type="avidemux", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        result = graph.apply_looping_modifications()

        self.assertEqual(result.nodes[1].type, "tsdemux")

    @patch("os.path.isfile", return_value=True)
    @patch("graph.VideosManager")
    def test_splitmuxsink_preserved_during_looping(self, mock_videos_cls, mock_isfile):
        """Test that splitmuxsink is preserved during looping modifications."""
        mock_videos_instance = MagicMock()
        mock_videos_instance.get_ts_path.return_value = "/videos/input/video.ts"
        mock_videos_cls.return_value = mock_videos_instance

        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.mp4"}),
                Node(id="1", type="qtdemux", data={}),
                Node(
                    id="2",
                    type="splitmuxsink",
                    data={"location": "/output/file_%02d.mp4", "max-size-time": "10"},
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        result = graph.apply_looping_modifications()

        # splitmuxsink should be preserved (not replaced)
        self.assertEqual(result.nodes[2].type, "splitmuxsink")
        # Properties should remain unchanged
        self.assertEqual(result.nodes[2].data["location"], "/output/file_%02d.mp4")
        self.assertEqual(result.nodes[2].data["max-size-time"], "10")

    @patch("os.path.isfile", return_value=True)
    @patch("graph.VideosManager")
    def test_original_graph_not_modified(self, mock_videos_cls, mock_isfile):
        """Test that apply_looping_modifications creates a deep copy."""
        mock_videos_instance = MagicMock()
        mock_videos_instance.get_ts_path.return_value = "/videos/input/video.ts"
        mock_videos_cls.return_value = mock_videos_instance

        original_graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.mp4"}),
                Node(id="1", type="qtdemux", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        # Store original values
        original_type = original_graph.nodes[0].type
        original_location = original_graph.nodes[0].data.get("location")

        # Apply modifications
        result = original_graph.apply_looping_modifications()

        # Verify original is unchanged
        self.assertEqual(original_graph.nodes[0].type, original_type)
        self.assertEqual(
            original_graph.nodes[0].data.get("location"), original_location
        )
        self.assertNotIn("loop", original_graph.nodes[0].data)

        # Verify result is modified
        self.assertEqual(result.nodes[0].type, "multifilesrc")
        self.assertEqual(result.nodes[0].data["loop"], "true")

    @patch("graph.VideosManager")
    def test_ts_path_not_found_raises_error(self, mock_videos_cls):
        """Test that ValueError is raised when get_ts_path returns None."""
        mock_videos_instance = MagicMock()
        mock_videos_instance.get_ts_path.return_value = None
        mock_videos_cls.return_value = mock_videos_instance

        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.xyz"}),
                Node(id="1", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
            ],
        )

        with self.assertRaises(ValueError) as cm:
            graph.apply_looping_modifications()

        self.assertIn("Cannot get TS path", str(cm.exception))

    @patch("graph.VideosManager")
    @patch("os.path.isfile")
    def test_ts_file_created_when_not_exists(self, mock_isfile, mock_videos_cls):
        """Test that TS file is created when it does not exist on disk."""
        mock_videos_instance = MagicMock()
        mock_videos_instance.get_ts_path.return_value = "/videos/input/video.ts"
        mock_videos_instance.get_video_path.return_value = "/videos/input/video.mp4"
        mock_videos_instance.ensure_ts_file.return_value = "/videos/input/video.ts"
        mock_videos_cls.return_value = mock_videos_instance
        # First call (checking if ts exists) returns False, subsequent calls return True
        mock_isfile.side_effect = [False, True]

        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.mp4"}),
                Node(id="1", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
            ],
        )

        result = graph.apply_looping_modifications()

        # Verify ensure_ts_file was called
        mock_videos_instance.ensure_ts_file.assert_called_once()
        self.assertEqual(result.nodes[0].data["location"], "video.ts")

    @patch("graph.VideosManager")
    @patch("os.path.isfile")
    def test_ts_conversion_failure_raises_error(self, mock_isfile, mock_videos_cls):
        """Test that ValueError is raised when TS conversion fails."""
        mock_videos_instance = MagicMock()
        mock_videos_instance.get_ts_path.return_value = "/videos/input/video.ts"
        mock_videos_instance.get_video_path.return_value = "/videos/input/video.mp4"
        mock_videos_instance.ensure_ts_file.return_value = None  # Conversion failed
        mock_videos_cls.return_value = mock_videos_instance
        mock_isfile.return_value = False

        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.mp4"}),
                Node(id="1", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
            ],
        )

        with self.assertRaises(ValueError) as cm:
            graph.apply_looping_modifications()

        self.assertIn("Failed to create TS file", str(cm.exception))

    @patch("graph.VideosManager")
    @patch("os.path.isfile")
    def test_source_video_not_found_raises_error(self, mock_isfile, mock_videos_cls):
        """Test that ValueError is raised when source video cannot be found."""
        mock_videos_instance = MagicMock()
        mock_videos_instance.get_ts_path.return_value = "/videos/input/video.ts"
        mock_videos_instance.get_video_path.return_value = None  # Source not found
        mock_videos_cls.return_value = mock_videos_instance
        mock_isfile.return_value = False

        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.mp4"}),
                Node(id="1", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
            ],
        )

        with self.assertRaises(ValueError) as cm:
            graph.apply_looping_modifications()

        self.assertIn("Input video 'video.mp4' is not available", str(cm.exception))

    @patch("graph.VideosManager")
    def test_empty_input_video_raises_clear_error(self, mock_videos_cls):
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": ""}),
                Node(id="1", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
            ],
        )

        with self.assertRaises(ValueError) as cm:
            graph.apply_looping_modifications()

        self.assertIn("No input video is selected", str(cm.exception))
        mock_videos_cls.return_value.get_ts_path.assert_not_called()

    @patch("graph.VideosManager")
    @patch("os.path.isfile")
    def test_multiple_modifications_in_complex_pipeline(
        self, mock_isfile, mock_videos_cls
    ):
        """Test looping modifications in a complex pipeline with tee."""
        mock_videos_instance = MagicMock()
        mock_videos_instance.get_ts_path.return_value = "/videos/input/video.ts"
        mock_videos_cls.return_value = mock_videos_instance
        mock_isfile.return_value = True  # TS file exists

        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.mp4"}),
                Node(id="1", type="qtdemux", data={}),
                Node(id="2", type="h264parse", data={}),
                Node(id="3", type="tee", data={"name": "t0"}),
                Node(id="4", type="queue", data={}),
                Node(
                    id="5",
                    type="splitmuxsink",
                    data={"location": "/output/file.mp4"},
                ),
                Node(id="6", type="queue", data={}),
                Node(id="7", type="gvadetect", data={"model": "yolo"}),
                Node(id="8", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="3", target="6"),
                Edge(id="6", source="6", target="7"),
                Edge(id="7", source="7", target="8"),
            ],
        )

        result = graph.apply_looping_modifications()

        # Check filesrc -> multifilesrc
        self.assertEqual(result.nodes[0].type, "multifilesrc")
        self.assertEqual(result.nodes[0].data["loop"], "true")
        self.assertEqual(result.nodes[0].data["location"], "video.ts")

        # Check qtdemux -> tsdemux
        self.assertEqual(result.nodes[1].type, "tsdemux")

        # Check splitmuxsink is preserved (not replaced)
        self.assertEqual(result.nodes[5].type, "splitmuxsink")
        self.assertEqual(result.nodes[5].data["location"], "/output/file.mp4")

        # Check other nodes are unchanged
        self.assertEqual(result.nodes[3].type, "tee")
        self.assertEqual(result.nodes[7].type, "gvadetect")
        self.assertEqual(result.nodes[8].type, "fakesink")

    @patch("graph.VideosManager")
    def test_filesrc_without_location(self, mock_videos_cls):
        """Test filesrc without location property is still modified."""
        mock_videos_instance = MagicMock()
        mock_videos_cls.return_value = mock_videos_instance

        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={}),
                Node(id="1", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
            ],
        )

        result = graph.apply_looping_modifications()

        # Type should be changed to multifilesrc
        self.assertEqual(result.nodes[0].type, "multifilesrc")
        self.assertEqual(result.nodes[0].data["loop"], "true")
        # No location to modify
        self.assertNotIn("location", result.nodes[0].data)
        # get_ts_path should not be called
        mock_videos_instance.get_ts_path.assert_not_called()

    @patch("os.path.isfile", return_value=True)
    @patch("graph.VideosManager")
    def test_flvdemux_replaced_with_tsdemux(self, mock_videos_cls, mock_isfile):
        """Test that flvdemux is replaced with tsdemux."""
        mock_videos_instance = MagicMock()
        mock_videos_instance.get_ts_path.return_value = "/videos/input/video.ts"
        mock_videos_cls.return_value = mock_videos_instance

        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.flv"}),
                Node(id="1", type="flvdemux", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        result = graph.apply_looping_modifications()

        self.assertEqual(result.nodes[1].type, "tsdemux")

    @patch("os.path.isfile", return_value=True)
    @patch("graph.VideosManager")
    def test_live_sources_raise_error(self, mock_videos_cls, mock_isfile):
        """Test that live sources (v4l2src, rtspsrc) raise an error."""
        mock_videos_instance = MagicMock()
        mock_videos_cls.return_value = mock_videos_instance

        graph = Graph(
            nodes=[
                Node(id="0", type="v4l2src", data={}),
                Node(id="1", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
            ],
        )

        with self.assertRaises(ValueError) as context:
            graph.apply_looping_modifications()

        self.assertIn(
            "Looping playback is not supported for live sources like v4l2src",
            str(context.exception),
        )


class TestUnifyModelInstanceIds(unittest.TestCase):
    """Test cases for Graph.unify_model_instance_ids method."""

    def test_same_device_and_model_get_same_instance_id(self):
        """Test that nodes with identical device and model get the same model-instance-id."""
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="gvadetect",
                    data={
                        "device": "GPU",
                        "model": "yolov8_detector",
                        "model-proc": "yolov8.json",
                    },
                ),
                Node(
                    id="1",
                    type="gvadetect",
                    data={
                        "device": "GPU",
                        "model": "yolov8_detector",
                        "model-proc": "different.json",
                    },
                ),
            ],
            edges=[],
        )

        result = graph.unify_model_instance_ids()

        # Both nodes should have the same model-instance-id
        self.assertEqual(
            result.nodes[0].data["model-instance-id"],
            result.nodes[1].data["model-instance-id"],
        )
        self.assertEqual(
            result.nodes[0].data["model-instance-id"], "gpu_yolov8_detector"
        )

    def test_different_device_get_different_instance_id(self):
        """Test that nodes with different devices get different model-instance-ids."""
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="gvadetect",
                    data={
                        "device": "GPU",
                        "model": "yolov8_detector",
                    },
                ),
                Node(
                    id="1",
                    type="gvadetect",
                    data={
                        "device": "CPU",
                        "model": "yolov8_detector",
                    },
                ),
            ],
            edges=[],
        )

        result = graph.unify_model_instance_ids()

        # Nodes should have different model-instance-ids
        self.assertNotEqual(
            result.nodes[0].data["model-instance-id"],
            result.nodes[1].data["model-instance-id"],
        )
        self.assertEqual(
            result.nodes[0].data["model-instance-id"], "gpu_yolov8_detector"
        )
        self.assertEqual(
            result.nodes[1].data["model-instance-id"], "cpu_yolov8_detector"
        )

    def test_different_model_get_different_instance_id(self):
        """Test that nodes with different models get different model-instance-ids."""
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="gvadetect",
                    data={
                        "device": "GPU",
                        "model": "yolov8_detector",
                    },
                ),
                Node(
                    id="1",
                    type="gvadetect",
                    data={
                        "device": "GPU",
                        "model": "resnet_classifier",
                    },
                ),
            ],
            edges=[],
        )

        result = graph.unify_model_instance_ids()

        # Nodes should have different model-instance-ids
        self.assertNotEqual(
            result.nodes[0].data["model-instance-id"],
            result.nodes[1].data["model-instance-id"],
        )
        self.assertEqual(
            result.nodes[0].data["model-instance-id"], "gpu_yolov8_detector"
        )
        self.assertEqual(
            result.nodes[1].data["model-instance-id"], "gpu_resnet_classifier"
        )

    def test_gvadetect_and_gvaclassify_with_same_params_get_same_id(self):
        """Test that gvadetect and gvaclassify with same device/model get same ID."""
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="gvadetect",
                    data={
                        "device": "GPU",
                        "model": "yolov8_detector",
                    },
                ),
                Node(
                    id="1",
                    type="gvaclassify",
                    data={
                        "device": "GPU",
                        "model": "yolov8_detector",
                    },
                ),
            ],
            edges=[],
        )

        result = graph.unify_model_instance_ids()

        # Both nodes should have the same model-instance-id
        self.assertEqual(
            result.nodes[0].data["model-instance-id"],
            result.nodes[1].data["model-instance-id"],
        )
        self.assertEqual(
            result.nodes[0].data["model-instance-id"], "gpu_yolov8_detector"
        )

    # TODO: batch-size workaround
    # Covers the "_bs<N>" suffix added in Graph.unify_model_instance_ids because DLSPS keeps
    # the batch-size of the first element that created a shared model instance. Remove this
    # test together with the workaround in graph.py.
    def test_different_batch_size_get_different_instance_id(self):
        """Nodes differing only in batch-size must not share a model instance."""
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="gvadetect",
                    data={
                        "device": "GPU",
                        "model": "yolov8_detector",
                        "batch-size": "1",
                    },
                ),
                Node(
                    id="1",
                    type="gvadetect",
                    data={
                        "device": "GPU",
                        "model": "yolov8_detector",
                        "batch-size": "8",
                    },
                ),
            ],
            edges=[],
        )

        result = graph.unify_model_instance_ids()

        self.assertEqual(
            result.nodes[0].data["model-instance-id"], "gpu_yolov8_detector_bs1"
        )
        self.assertEqual(
            result.nodes[1].data["model-instance-id"], "gpu_yolov8_detector_bs8"
        )

    # TODO: batch-size workaround
    # Guards that the "_bs<N>" suffix does not split instances of nodes with the same batch-size.
    # Adjust or remove together with the workaround in graph.py.
    def test_same_batch_size_get_same_instance_id(self):
        """Nodes with identical device, model and batch-size still share an instance."""
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="gvadetect",
                    data={
                        "device": "GPU",
                        "model": "yolov8_detector",
                        "batch-size": "8",
                    },
                ),
                Node(
                    id="1",
                    type="gvaclassify",
                    data={
                        "device": "GPU",
                        "model": "yolov8_detector",
                        "batch-size": "8",
                    },
                ),
            ],
            edges=[],
        )

        result = graph.unify_model_instance_ids()

        self.assertEqual(
            result.nodes[0].data["model-instance-id"],
            result.nodes[1].data["model-instance-id"],
        )

    def test_other_node_types_not_modified(self):
        """Test that non-gva inference nodes are not modified."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="queue", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        result = graph.unify_model_instance_ids()

        # None of these nodes should have model-instance-id
        for node in result.nodes:
            self.assertNotIn("model-instance-id", node.data)

    def test_empty_graph(self):
        """Test that empty graph is handled correctly."""
        graph = Graph(nodes=[], edges=[])

        result = graph.unify_model_instance_ids()

        self.assertEqual(len(result.nodes), 0)
        self.assertEqual(len(result.edges), 0)

    def test_nodes_without_device_or_model_properties(self):
        """Test that nodes missing device or model properties get sanitized IDs."""
        graph = Graph(
            nodes=[
                Node(id="0", type="gvadetect", data={}),
                Node(id="1", type="gvaclassify", data={"device": "GPU"}),
                Node(id="2", type="gvadetect", data={"model": "yolov8"}),
            ],
            edges=[],
        )

        result = graph.unify_model_instance_ids()

        # Node without any properties gets empty string combination
        self.assertEqual(result.nodes[0].data["model-instance-id"], "_")
        # Node with only device
        self.assertEqual(result.nodes[1].data["model-instance-id"], "gpu_")
        # Node with only model
        self.assertEqual(result.nodes[2].data["model-instance-id"], "_yolov8")

    def test_special_characters_sanitized(self):
        """Test that special characters in device and model are sanitized."""
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="gvadetect",
                    data={
                        "device": "GPU.0",
                        "model": "yolov8/detector@v1",
                    },
                ),
                Node(
                    id="1",
                    type="gvaclassify",
                    data={
                        "device": "NPU (Intel)",
                        "model": "model name with spaces",
                    },
                ),
            ],
            edges=[],
        )

        result = graph.unify_model_instance_ids()

        # Special characters should be replaced with underscores
        self.assertEqual(
            result.nodes[0].data["model-instance-id"], "gpu_0_yolov8_detector_v1"
        )
        self.assertEqual(
            result.nodes[1].data["model-instance-id"],
            "npu__intel__model_name_with_spaces",
        )

    def test_uppercase_converted_to_lowercase(self):
        """Test that uppercase characters are converted to lowercase."""
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="gvadetect",
                    data={
                        "device": "GPU",
                        "model": "YOLOv8_Detector",
                    },
                ),
            ],
            edges=[],
        )

        result = graph.unify_model_instance_ids()

        # All characters should be lowercase
        self.assertEqual(
            result.nodes[0].data["model-instance-id"], "gpu_yolov8_detector"
        )
        self.assertTrue(result.nodes[0].data["model-instance-id"].islower())

    def test_original_graph_not_modified(self):
        """Test that the original graph is not modified (deep copy is used)."""
        original_graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="gvadetect",
                    data={
                        "device": "GPU",
                        "model": "yolov8_detector",
                    },
                ),
            ],
            edges=[],
        )

        result = original_graph.unify_model_instance_ids()

        # Original graph should not have model-instance-id
        self.assertNotIn("model-instance-id", original_graph.nodes[0].data)
        # Result graph should have model-instance-id
        self.assertIn("model-instance-id", result.nodes[0].data)

    def test_multiple_nodes_complex_scenario(self):
        """Test a complex scenario with multiple nodes of different types."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(
                    id="1",
                    type="gvadetect",
                    data={"device": "GPU", "model": "yolov8_detector"},
                ),
                Node(id="2", type="queue", data={}),
                Node(
                    id="3",
                    type="gvaclassify",
                    data={"device": "GPU", "model": "resnet_classifier"},
                ),
                Node(
                    id="4",
                    type="gvadetect",
                    data={"device": "GPU", "model": "yolov8_detector"},
                ),
                Node(
                    id="5",
                    type="gvaclassify",
                    data={"device": "CPU", "model": "resnet_classifier"},
                ),
                Node(id="6", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="5", target="6"),
            ],
        )

        result = graph.unify_model_instance_ids()

        # Non-gva nodes should not have model-instance-id
        self.assertNotIn("model-instance-id", result.nodes[0].data)
        self.assertNotIn("model-instance-id", result.nodes[2].data)
        self.assertNotIn("model-instance-id", result.nodes[6].data)

        # Nodes 1 and 4 have same device and model -> same ID
        self.assertEqual(
            result.nodes[1].data["model-instance-id"],
            result.nodes[4].data["model-instance-id"],
        )
        self.assertEqual(
            result.nodes[1].data["model-instance-id"], "gpu_yolov8_detector"
        )

        # Node 3 has different model -> different ID
        self.assertEqual(
            result.nodes[3].data["model-instance-id"], "gpu_resnet_classifier"
        )

        # Node 5 has different device -> different ID from node 3
        self.assertNotEqual(
            result.nodes[3].data["model-instance-id"],
            result.nodes[5].data["model-instance-id"],
        )
        self.assertEqual(
            result.nodes[5].data["model-instance-id"], "cpu_resnet_classifier"
        )

    def test_full_pipeline_build_with_multiple_tee_branches_and_model_sharing(self):
        """Test that model-instance-ids are correctly unified across multiple tee branches.

        This test simulates a complex scenario where:
        - Pipeline has multiple tee branches
        - The same models are used across different branches
        - Model instance IDs should be unified when device and model match
        """
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "test.mp4"}),
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="tee", data={"name": "t"}),
                # Branch 1: GPU yolov8 -> GPU resnet
                Node(id="3", type="queue", data={}),
                Node(
                    id="4",
                    type="gvadetect",
                    data={"device": "GPU", "model": "yolov8_detector"},
                ),
                Node(
                    id="5",
                    type="gvaclassify",
                    data={"device": "GPU", "model": "resnet_classifier"},
                ),
                Node(id="6", type="fakesink", data={}),
                # Branch 2: GPU yolov8 -> CPU resnet
                Node(id="7", type="queue", data={}),
                Node(
                    id="8",
                    type="gvadetect",
                    data={"device": "GPU", "model": "yolov8_detector"},
                ),
                Node(
                    id="9",
                    type="gvaclassify",
                    data={"device": "CPU", "model": "resnet_classifier"},
                ),
                Node(id="10", type="fakesink", data={}),
                # Branch 3: CPU mobilenet
                Node(id="11", type="queue", data={}),
                Node(
                    id="12",
                    type="gvadetect",
                    data={"device": "CPU", "model": "mobilenet_detector"},
                ),
                Node(id="13", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                # Branch 1
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="4", target="5"),
                Edge(id="5", source="5", target="6"),
                # Branch 2
                Edge(id="6", source="2", target="7"),
                Edge(id="7", source="7", target="8"),
                Edge(id="8", source="8", target="9"),
                Edge(id="9", source="9", target="10"),
                # Branch 3
                Edge(id="10", source="2", target="11"),
                Edge(id="11", source="11", target="12"),
                Edge(id="12", source="12", target="13"),
            ],
        )

        result = graph.unify_model_instance_ids()

        # Verify non-inference nodes don't have model-instance-id
        for node_id in ["0", "1", "2", "3", "6", "7", "10", "11", "13"]:
            node = next(n for n in result.nodes if n.id == node_id)
            self.assertNotIn("model-instance-id", node.data)

        # Get inference nodes
        detect_gpu_yolov8_branch1 = next(n for n in result.nodes if n.id == "4")
        classify_gpu_resnet_branch1 = next(n for n in result.nodes if n.id == "5")
        detect_gpu_yolov8_branch2 = next(n for n in result.nodes if n.id == "8")
        classify_cpu_resnet_branch2 = next(n for n in result.nodes if n.id == "9")
        detect_cpu_mobilenet_branch3 = next(n for n in result.nodes if n.id == "12")

        # Verify that GPU yolov8 detectors in branch1 and branch2 share the same instance ID
        self.assertEqual(
            detect_gpu_yolov8_branch1.data["model-instance-id"],
            detect_gpu_yolov8_branch2.data["model-instance-id"],
        )
        self.assertEqual(
            detect_gpu_yolov8_branch1.data["model-instance-id"],
            "gpu_yolov8_detector",
        )

        # Verify GPU resnet classifier has correct ID
        self.assertEqual(
            classify_gpu_resnet_branch1.data["model-instance-id"],
            "gpu_resnet_classifier",
        )

        # Verify CPU resnet classifier has different ID from GPU version
        self.assertEqual(
            classify_cpu_resnet_branch2.data["model-instance-id"],
            "cpu_resnet_classifier",
        )
        self.assertNotEqual(
            classify_gpu_resnet_branch1.data["model-instance-id"],
            classify_cpu_resnet_branch2.data["model-instance-id"],
        )

        # Verify CPU mobilenet has unique ID
        self.assertEqual(
            detect_cpu_mobilenet_branch3.data["model-instance-id"],
            "cpu_mobilenet_detector",
        )

        # Verify all IDs are unique except for the shared GPU yolov8
        all_instance_ids = [
            detect_gpu_yolov8_branch1.data["model-instance-id"],
            classify_gpu_resnet_branch1.data["model-instance-id"],
            detect_gpu_yolov8_branch2.data["model-instance-id"],
            classify_cpu_resnet_branch2.data["model-instance-id"],
            detect_cpu_mobilenet_branch3.data["model-instance-id"],
        ]
        unique_ids = set(all_instance_ids)
        # Should have 4 unique IDs (GPU yolov8 is shared, so counted once)
        self.assertEqual(len(unique_ids), 4)


class TestStripWatermarkIfAllSinksAreFake(unittest.TestCase):
    """Tests for Graph.strip_watermark_if_all_sinks_are_fake()."""

    def test_removes_watermark_when_all_sinks_are_fakesink(self):
        """gvawatermark should be removed and edges reconnected when every sink is fakesink."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.mp4"}),
                Node(id="1", type="gvawatermark", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        result = graph.strip_watermark_if_all_sinks_are_fake()

        # gvawatermark node should be removed
        result_types = {n.type for n in result.nodes}
        self.assertNotIn("gvawatermark", result_types)
        self.assertEqual(len(result.nodes), 2)

        # Edge should reconnect: filesrc -> fakesink
        self.assertEqual(len(result.edges), 1)
        self.assertEqual(result.edges[0].source, "0")
        self.assertEqual(result.edges[0].target, "2")

    def test_returns_self_when_not_all_sinks_are_fakesink(self):
        """Graph should be returned unchanged if any sink is not fakesink."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={}),
                Node(id="1", type="gvawatermark", data={}),
                Node(id="2", type="fakesink", data={}),
                Node(id="3", type="autovideosink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="1", target="3"),
            ],
        )

        result = graph.strip_watermark_if_all_sinks_are_fake()

        self.assertIs(result, graph)  # same object, not a copy

    def test_returns_self_when_no_sinks(self):
        """Graph should be returned unchanged if there are no sink nodes at all."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={}),
                Node(id="1", type="gvawatermark", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
            ],
        )

        result = graph.strip_watermark_if_all_sinks_are_fake()

        self.assertIs(result, graph)

    def test_returns_self_when_output_placeholder_present(self):
        """Graph should be returned unchanged if OUTPUT_PLACEHOLDER node exists."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={}),
                Node(id="1", type="gvawatermark", data={}),
                Node(id="2", type=OUTPUT_PLACEHOLDER, data={}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="1", target="3"),
            ],
        )

        result = graph.strip_watermark_if_all_sinks_are_fake()

        self.assertIs(result, graph)

    def test_returns_self_when_no_watermark_nodes(self):
        """Graph should be returned unchanged if there are no gvawatermark nodes."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={}),
                Node(id="1", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
            ],
        )

        result = graph.strip_watermark_if_all_sinks_are_fake()

        self.assertIs(result, graph)

    def test_removes_multiple_watermark_nodes(self):
        """All gvawatermark nodes should be removed when every sink is fakesink."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={}),
                Node(id="1", type="gvawatermark", data={}),
                Node(id="2", type="queue", data={}),
                Node(id="3", type="gvawatermark", data={}),
                Node(id="4", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
            ],
        )

        result = graph.strip_watermark_if_all_sinks_are_fake()

        result_types = [n.type for n in result.nodes]
        self.assertNotIn("gvawatermark", result_types)
        self.assertEqual(len(result.nodes), 3)  # filesrc, queue, fakesink

        # Verify connectivity: filesrc -> queue -> fakesink
        edges_by_source = {e.source: e.target for e in result.edges}
        self.assertEqual(edges_by_source["0"], "2")  # filesrc -> queue
        self.assertEqual(edges_by_source["2"], "4")  # queue -> fakesink

    def test_reconnects_fan_out_edges(self):
        """Removing a watermark with multiple outgoing edges should reconnect all targets."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={}),
                Node(id="1", type="gvawatermark", data={}),
                Node(id="2", type="fakesink", data={"name": "sink1"}),
                Node(id="3", type="fakesink", data={"name": "sink2"}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="1", target="3"),
            ],
        )

        result = graph.strip_watermark_if_all_sinks_are_fake()

        self.assertEqual(len(result.nodes), 3)
        self.assertEqual(len(result.edges), 2)

        targets = {e.target for e in result.edges}
        sources = {e.source for e in result.edges}
        self.assertEqual(targets, {"2", "3"})
        self.assertEqual(sources, {"0"})

    def test_reconnects_fan_in_edges(self):
        """Removing a watermark with multiple incoming edges should reconnect all sources."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "a.mp4"}),
                Node(id="1", type="filesrc", data={"location": "b.mp4"}),
                Node(id="2", type="gvawatermark", data={}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="2"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        )

        result = graph.strip_watermark_if_all_sinks_are_fake()

        self.assertEqual(len(result.nodes), 3)
        self.assertEqual(len(result.edges), 2)

        sources = {e.source for e in result.edges}
        self.assertEqual(sources, {"0", "1"})
        self.assertTrue(all(e.target == "3" for e in result.edges))

    def test_does_not_modify_original_graph(self):
        """The original graph should not be modified when watermark is removed."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={}),
                Node(id="1", type="gvawatermark", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        result = graph.strip_watermark_if_all_sinks_are_fake()

        # Original should still have gvawatermark
        self.assertEqual(len(graph.nodes), 3)
        self.assertTrue(any(n.type == "gvawatermark" for n in graph.nodes))
        self.assertEqual(len(graph.edges), 2)

        # Result should not
        self.assertEqual(len(result.nodes), 2)
        self.assertFalse(any(n.type == "gvawatermark" for n in result.nodes))

    def test_multiple_fakesinks_all_fake(self):
        """Watermark removed when there are multiple fakesinks and nothing else."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={}),
                Node(id="1", type="gvawatermark", data={}),
                Node(id="2", type="fakesink", data={"name": "s1"}),
                Node(id="3", type="fakesink", data={"name": "s2"}),
                Node(id="4", type="fakesink", data={"name": "s3"}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="1", target="3"),
                Edge(id="3", source="1", target="4"),
            ],
        )

        result = graph.strip_watermark_if_all_sinks_are_fake()

        self.assertNotIn("gvawatermark", {n.type for n in result.nodes})
        self.assertEqual(len(result.nodes), 4)
        self.assertEqual(len(result.edges), 3)

    def test_edge_ids_are_unique_after_reconnection(self):
        """All edge IDs in the result graph should be unique strings."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={}),
                Node(id="1", type="gvawatermark", data={}),
                Node(id="2", type="fakesink", data={"name": "s1"}),
                Node(id="3", type="fakesink", data={"name": "s2"}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="1", target="3"),
            ],
        )

        result = graph.strip_watermark_if_all_sinks_are_fake()

        edge_ids = [e.id for e in result.edges]
        self.assertEqual(len(edge_ids), len(set(edge_ids)), "Edge IDs must be unique")

    def test_removes_chained_watermarks_with_unique_ids(self):
        """Direct ``gvawatermark -> gvawatermark`` chain must be fully removed.

        This is the adversarial case for the reconnection logic: the edge
        added when the first watermark is dropped immediately becomes an
        input of the second watermark, so it is removed again in the
        next iteration. The end result must be a single ``src -> sink``
        edge with an ID that does not collide with any other edge in the
        resulting graph.
        """
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={}),
                Node(id="1", type="gvawatermark", data={}),
                Node(id="2", type="gvawatermark", data={}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        )

        result = graph.strip_watermark_if_all_sinks_are_fake()

        # Both watermark nodes are gone, only src and sink remain.
        result_types = [n.type for n in result.nodes]
        self.assertNotIn("gvawatermark", result_types)
        self.assertEqual(len(result.nodes), 2)

        # Exactly one edge connecting filesrc directly to fakesink.
        self.assertEqual(len(result.edges), 1)
        self.assertEqual(result.edges[0].source, "0")
        self.assertEqual(result.edges[0].target, "3")

        # Edge IDs are unique strings.
        edge_ids = [e.id for e in result.edges]
        self.assertEqual(len(edge_ids), len(set(edge_ids)))


class TestPrepareMainOutputPlaceholder(unittest.TestCase):
    """Test cases for Graph.prepare_main_output_placeholder method."""

    def test_named_fakesink_is_converted_to_placeholder(self):
        """Test that fakesink with name='default_output_sink' is converted to placeholder."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.mp4"}),
                Node(id="1", type="decodebin3", data={}),
                Node(
                    id="2",
                    type="fakesink",
                    data={"name": "default_output_sink", "sync": "false"},
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        result = graph.prepare_main_output_placeholder()

        # Check that fakesink is converted to OUTPUT_PLACEHOLDER
        self.assertEqual(result.nodes[2].type, OUTPUT_PLACEHOLDER)
        # Check that all properties are cleared
        self.assertEqual(result.nodes[2].data, {})

    def test_single_unnamed_fakesink_is_converted_to_placeholder(self):
        """Test that single fakesink without name is automatically converted to placeholder."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.mp4"}),
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="fakesink", data={"sync": "false"}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        result = graph.prepare_main_output_placeholder()

        # Check that the single fakesink is converted to OUTPUT_PLACEHOLDER
        self.assertEqual(result.nodes[2].type, OUTPUT_PLACEHOLDER)
        # Check that all properties are cleared
        self.assertEqual(result.nodes[2].data, {})

    def test_gvagenai_single_unnamed_fakesink_is_not_converted(self):
        """Test that gvagenai pipelines keep a single unnamed fakesink as metadata-only sink."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.mp4"}),
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="videoconvert", data={}),
                Node(id="3", type="gvagenai", data={"model-path": "model.xml"}),
                Node(id="4", type="fakesink", data={"sync": "false"}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
            ],
        )

        result = graph.prepare_main_output_placeholder()

        # For gvagenai metadata-only pipelines, unnamed fakesink should remain unchanged.
        self.assertEqual(result.nodes[4].type, "fakesink")
        self.assertEqual(result.nodes[4].data, {"sync": "false"})

    def test_single_named_non_default_fakesink_is_auto_selected(self):
        """Test that single fakesink with non-default name is automatically selected."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.mp4"}),
                Node(id="1", type="decodebin3", data={}),
                Node(
                    id="2",
                    type="fakesink",
                    data={"name": "my_custom_sink", "sync": "false"},
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        result = graph.prepare_main_output_placeholder()

        # Check that the single fakesink is converted to OUTPUT_PLACEHOLDER
        # even though it has a name different from "default_output_sink"
        self.assertEqual(result.nodes[2].type, OUTPUT_PLACEHOLDER)
        # Check that all properties including custom name are cleared
        self.assertEqual(result.nodes[2].data, {})

    def test_named_fakesink_takes_precedence_over_others(self):
        """Test that named fakesink is preferred even when multiple fakesinks exist."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.mp4"}),
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="tee", data={"name": "t"}),
                Node(id="3", type="fakesink", data={"sync": "false"}),
                Node(
                    id="4",
                    type="fakesink",
                    data={"name": "default_output_sink", "sync": "true"},
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="2", target="4"),
            ],
        )

        result = graph.prepare_main_output_placeholder()

        # Check that only the named fakesink is converted
        self.assertEqual(result.nodes[3].type, "fakesink")  # unchanged
        self.assertEqual(result.nodes[4].type, OUTPUT_PLACEHOLDER)
        self.assertEqual(result.nodes[4].data, {})

    def test_multiple_unnamed_fakesinks_raises_error(self):
        """Test that multiple fakesinks without explicit naming raises ValueError."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.mp4"}),
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="tee", data={"name": "t"}),
                Node(id="3", type="fakesink", data={"sync": "false"}),
                Node(id="4", type="fakesink", data={"sync": "true"}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="2", target="4"),
            ],
        )

        with self.assertRaises(ValueError) as context:
            graph.prepare_main_output_placeholder()

        self.assertIn("Found 2 fakesink nodes", str(context.exception))
        self.assertIn("name=default_output_sink", str(context.exception))

    def test_multiple_named_default_output_sinks_raises_error(self):
        """Test that multiple fakesinks with name='default_output_sink' raises ValueError."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.mp4"}),
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="tee", data={"name": "t"}),
                Node(
                    id="3",
                    type="fakesink",
                    data={"name": "default_output_sink", "sync": "false"},
                ),
                Node(
                    id="4",
                    type="fakesink",
                    data={"name": "default_output_sink", "sync": "true"},
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="2", target="4"),
            ],
        )

        with self.assertRaises(ValueError) as context:
            graph.prepare_main_output_placeholder()

        self.assertIn("Found 2 fakesink nodes", str(context.exception))
        self.assertIn("name='default_output_sink'", str(context.exception))

    def test_no_fakesink_raises_error(self):
        """Test that graph without any fakesink raises ValueError."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.mp4"}),
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="autovideosink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        with self.assertRaises(ValueError) as context:
            graph.prepare_main_output_placeholder()

        self.assertIn("No fakesink found", str(context.exception))


class TestPrepareIntermediateOutputSinks(unittest.TestCase):
    """Test cases for Graph.prepare_intermediate_output_sinks method."""

    def test_filesink_location_updated_with_correct_naming(self):
        """Test that filesink location is updated with the intermediate naming convention."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.mp4"}),
                Node(
                    id="1",
                    type="filesink",
                    data={"location": "/tmp/output-video.mp4"},
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
            ],
        )

        result = graph.prepare_intermediate_output_sinks("/output/job/pipeline", 0)

        self.assertEqual(
            result.nodes[1].data["location"],
            "/output/job/pipeline/intermediate_stream000_output-video.mp4",
        )

    def test_stream_index_is_zero_padded_three_digits(self):
        """Test that stream index is zero-padded to three digits."""
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="filesink",
                    data={"location": "/tmp/out.mp4"},
                ),
            ],
            edges=[],
        )

        result = graph.prepare_intermediate_output_sinks("/output/dir", 5)
        self.assertIn("stream005", result.nodes[0].data["location"])

        result = graph.prepare_intermediate_output_sinks("/output/dir", 42)
        self.assertIn("stream042", result.nodes[0].data["location"])

        result = graph.prepare_intermediate_output_sinks("/output/dir", 123)
        self.assertIn("stream123", result.nodes[0].data["location"])

    def test_extension_defaults_to_mp4_when_missing(self):
        """Test that .mp4 is used as default extension when location has no extension."""
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="filesink",
                    data={"location": "/tmp/outputfile"},
                ),
            ],
            edges=[],
        )

        result = graph.prepare_intermediate_output_sinks("/output/dir", 0)

        self.assertTrue(result.nodes[0].data["location"].endswith(".mp4"))

    def test_original_extension_preserved(self):
        """Test that original file extension from location is preserved."""
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="filesink",
                    data={"location": "/tmp/output.avi"},
                ),
            ],
            edges=[],
        )

        result = graph.prepare_intermediate_output_sinks("/output/dir", 0)

        self.assertTrue(result.nodes[0].data["location"].endswith(".avi"))

    def test_splitmuxsink_with_max_files_gets_pattern(self):
        """Test that splitmuxsink with max-files > 0 gets _%03d pattern in filename."""
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="splitmuxsink",
                    data={"location": "/tmp/recording.mp4", "max-files": "5"},
                ),
            ],
            edges=[],
        )

        result = graph.prepare_intermediate_output_sinks("/output/dir", 0)

        self.assertIn("_%03d", result.nodes[0].data["location"])
        self.assertEqual(
            result.nodes[0].data["location"],
            "/output/dir/intermediate_stream000_recording_%03d.mp4",
        )

    def test_splitmuxsink_without_max_files_no_pattern(self):
        """Test that splitmuxsink without max-files does not get the pattern."""
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="splitmuxsink",
                    data={"location": "/tmp/recording.mp4"},
                ),
            ],
            edges=[],
        )

        result = graph.prepare_intermediate_output_sinks("/output/dir", 0)

        self.assertNotIn("_%03d", result.nodes[0].data["location"])

    def test_splitmuxsink_with_max_files_zero_no_pattern(self):
        """Test that splitmuxsink with max-files=0 does not get the pattern."""
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="splitmuxsink",
                    data={"location": "/tmp/recording.mp4", "max-files": "0"},
                ),
            ],
            edges=[],
        )

        result = graph.prepare_intermediate_output_sinks("/output/dir", 0)

        self.assertNotIn("_%03d", result.nodes[0].data["location"])

    def test_non_sink_nodes_are_not_modified(self):
        """Test that non-sink nodes are not affected."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "/tmp/input.mp4"}),
                Node(id="1", type="queue", data={}),
                Node(
                    id="2",
                    type="filesink",
                    data={"location": "/tmp/output.mp4"},
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        result = graph.prepare_intermediate_output_sinks("/output/dir", 0)

        # filesrc location should not be changed
        self.assertEqual(result.nodes[0].data["location"], "/tmp/input.mp4")
        # queue should remain unchanged
        self.assertEqual(result.nodes[1].data, {})

    def test_sink_without_location_is_not_modified(self):
        """Test that sink nodes without location property are skipped."""
        graph = Graph(
            nodes=[
                Node(id="0", type="fakesink", data={"sync": "false"}),
            ],
            edges=[],
        )

        result = graph.prepare_intermediate_output_sinks("/output/dir", 0)

        # fakesink has no location, so it should remain unchanged
        self.assertEqual(result.nodes[0].data, {"sync": "false"})

    def test_file_stem_is_slugified(self):
        """Test that the file stem from location is slugified."""
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="filesink",
                    data={"location": "/tmp/My Output File (1).mp4"},
                ),
            ],
            edges=[],
        )

        result = graph.prepare_intermediate_output_sinks("/output/dir", 0)

        location = result.nodes[0].data["location"]
        # Slugified stem should not contain spaces or special characters
        self.assertNotIn(" ", location)
        self.assertIn("intermediate_stream000_", location)

    def test_multiple_sinks_all_updated(self):
        """Test that all sink nodes with location are updated."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "video.mp4"}),
                Node(id="1", type="tee", data={"name": "t"}),
                Node(
                    id="2",
                    type="splitmuxsink",
                    data={"location": "/tmp/split.mp4", "max-files": "3"},
                ),
                Node(
                    id="3",
                    type="filesink",
                    data={"location": "/tmp/full.mp4"},
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="1", target="3"),
            ],
        )

        result = graph.prepare_intermediate_output_sinks("/output/dir", 2)

        # splitmuxsink with max-files > 0 should have pattern
        self.assertEqual(
            result.nodes[2].data["location"],
            "/output/dir/intermediate_stream002_split_%03d.mp4",
        )
        # filesink should not have pattern
        self.assertEqual(
            result.nodes[3].data["location"],
            "/output/dir/intermediate_stream002_full.mp4",
        )

    def test_returns_self(self):
        """Test that method returns the Graph object for chaining."""
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="filesink",
                    data={"location": "/tmp/out.mp4"},
                ),
            ],
            edges=[],
        )

        result = graph.prepare_intermediate_output_sinks("/output/dir", 0)

        self.assertIs(result, graph)

    def test_multifilesink_preserves_printf_int_specifier(self):
        """printf-style %05d in multifilesink location must survive slugify."""
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesink",
                    data={"location": "/images/output/vlm_frame_%05d.jpeg"},
                ),
            ],
            edges=[],
        )

        result = graph.prepare_intermediate_output_sinks("/output/dir", 0)

        self.assertEqual(
            result.nodes[0].data["location"],
            "/output/dir/intermediate_stream000_vlm_frame_%05d.jpeg",
        )

    def test_filesink_preserves_bare_percent_d_specifier(self):
        """A bare %d specifier must survive slugify as well."""
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesink",
                    data={"location": "/tmp/frame_%d.png"},
                ),
            ],
            edges=[],
        )

        result = graph.prepare_intermediate_output_sinks("/output/dir", 3)

        self.assertEqual(
            result.nodes[0].data["location"],
            "/output/dir/intermediate_stream003_frame_%d.png",
        )


class TestValidateBrokerMetadataPublishers(unittest.TestCase):
    """Test cases for Graph.validate_broker_metadata_publishers method."""

    @staticmethod
    def _graph(data: dict) -> Graph:
        return Graph(nodes=[Node(id="0", type="gvametapublish", data=data)], edges=[])

    def test_configured_mqtt_publisher_passes(self):
        """A broker publisher with address and topic is accepted."""
        graph = self._graph(
            {"method": "mqtt", "address": "broker:1883", "topic": "vippet"}
        )
        graph.validate_broker_metadata_publishers()

    def test_file_publisher_is_ignored(self):
        """A file publisher needs no broker settings."""
        graph = self._graph({"method": "file", "file-path": "/dev/null"})
        graph.validate_broker_metadata_publishers()

    def test_publisher_without_method_is_ignored(self):
        """A gvametapublish without an explicit method defaults to file."""
        self._graph({}).validate_broker_metadata_publishers()

    def test_missing_address_raises(self):
        """An empty address would silently fail to connect at runtime."""
        graph = self._graph({"method": "mqtt", "address": "", "topic": "vippet"})

        with self.assertRaises(ValueError) as ctx:
            graph.validate_broker_metadata_publishers()

        self.assertIn("address", str(ctx.exception))

    def test_missing_address_and_topic_raises_once(self):
        """Both missing properties are reported in a single message."""
        graph = self._graph({"method": "mqtt"})

        with self.assertRaises(ValueError) as ctx:
            graph.validate_broker_metadata_publishers()

        message = str(ctx.exception)
        self.assertIn("address and topic", message)
        self.assertIn("are empty", message)

    def test_whitespace_only_topic_raises(self):
        """Whitespace is not a usable topic."""
        graph = self._graph(
            {"method": "mqtt", "address": "broker:1883", "topic": "   "}
        )

        with self.assertRaises(ValueError) as ctx:
            graph.validate_broker_metadata_publishers()

        self.assertIn("topic", str(ctx.exception))


class TestUnifyAllElementNamesMqttClientId(unittest.TestCase):
    """Explicit MQTT client IDs must be unique per pipeline and stream."""

    @staticmethod
    def _graph(publisher_data: dict[str, str]) -> Graph:
        return Graph(
            nodes=[
                Node(id="0", type="fakesrc", data={}),
                Node(id="1", type="gvametapublish", data=publisher_data),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

    def test_explicit_client_id_is_unique_per_stream(self):
        graph = self._graph(
            {
                "method": "mqtt",
                "address": "mqtt-broker:1883",
                "mqtt-client-id": "vippet",
            }
        )

        first = graph.unify_all_element_names(0, 0)
        second = graph.unify_all_element_names(0, 1)

        self.assertEqual(first.nodes[1].data["mqtt-client-id"], "vippet_0_0")
        self.assertEqual(second.nodes[1].data["mqtt-client-id"], "vippet_0_1")
        self.assertEqual(graph.nodes[1].data["mqtt-client-id"], "vippet")

    def test_empty_client_id_is_left_for_generation(self):
        graph = self._graph({"method": "mqtt", "mqtt-client-id": ""})

        result = graph.unify_all_element_names(0, 1)

        self.assertEqual(result.nodes[1].data["mqtt-client-id"], "")

    def test_missing_client_id_is_not_added(self):
        graph = self._graph({"method": "mqtt"})

        result = graph.unify_all_element_names(0, 1)

        self.assertNotIn("mqtt-client-id", result.nodes[1].data)


class TestInjectMetadataFilePaths(unittest.TestCase):
    """Test cases for Graph.inject_metadata_file_paths method."""

    def test_single_gvametapublish_sets_correct_properties(self):
        """Test that method=file, file-format=json-lines and file-path are set on a single node."""
        graph = Graph(
            nodes=[
                Node(id="0", type="fakesrc", data={}),
                Node(id="1", type="gvametaconvert", data={"add-empty-results": "true"}),
                Node(id="2", type="gvametapublish", data={}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        )

        _ = graph.inject_metadata_file_paths("/metadata/job/pipeline")

        node = graph.nodes[2]
        self.assertEqual(node.data["method"], "file")
        self.assertEqual(node.data["file-format"], "json-lines")
        self.assertEqual(
            node.data["file-path"], "/metadata/job/pipeline/metadata_2.jsonl"
        )

    def test_single_gvametapublish_returns_one_path(self):
        """Test that exactly one path is returned for a single gvametapublish node."""
        graph = Graph(
            nodes=[
                Node(id="0", type="fakesrc", data={}),
                Node(id="1", type="gvametapublish", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        paths = graph.inject_metadata_file_paths("/metadata/job/pipeline")

        self.assertEqual(len(paths), 1)
        self.assertEqual(paths[0], "/metadata/job/pipeline/metadata_1.jsonl")

    def test_multiple_gvametapublish_nodes_all_injected(self):
        """Test that all gvametapublish nodes are injected when multiple are present."""
        graph = Graph(
            nodes=[
                Node(id="0", type="fakesrc", data={}),
                Node(id="1", type="gvametaconvert", data={}),
                Node(id="2", type="gvametapublish", data={}),
                Node(id="3", type="tee", data={"name": "t"}),
                Node(id="4", type="gvametapublish", data={}),
                Node(id="5", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="3", target="4"),
                Edge(id="4", source="3", target="5"),
            ],
        )

        paths = graph.inject_metadata_file_paths("/metadata/job/pipeline")

        self.assertEqual(len(paths), 2)
        self.assertEqual(paths[0], "/metadata/job/pipeline/metadata_2.jsonl")
        self.assertEqual(paths[1], "/metadata/job/pipeline/metadata_4.jsonl")
        self.assertEqual(
            graph.nodes[2].data["file-path"], "/metadata/job/pipeline/metadata_2.jsonl"
        )
        self.assertEqual(
            graph.nodes[4].data["file-path"], "/metadata/job/pipeline/metadata_4.jsonl"
        )

    def test_no_gvametapublish_returns_empty_list(self):
        """Test that an empty list is returned when no gvametapublish node exists."""
        graph = Graph(
            nodes=[
                Node(id="0", type="fakesrc", data={}),
                Node(id="1", type="gvametaconvert", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        paths = graph.inject_metadata_file_paths("/metadata/job/pipeline")

        self.assertEqual(paths, [])

    def test_file_path_uses_node_id_in_filename(self):
        """Test that the generated filename includes the node id."""
        graph = Graph(
            nodes=[
                Node(id="42", type="gvametapublish", data={}),
            ],
            edges=[],
        )

        paths = graph.inject_metadata_file_paths("/metadata")

        self.assertEqual(paths[0], "/metadata/metadata_42.jsonl")

    def test_existing_properties_are_overwritten(self):
        """Test that pre-existing method, file-format and file-path values are overwritten."""
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="gvametapublish",
                    data={
                        "method": "file",
                        "file-format": "json",
                        "file-path": "/old/path.jsonl",
                    },
                ),
            ],
            edges=[],
        )

        paths = graph.inject_metadata_file_paths("/metadata/new")

        node = graph.nodes[0]
        self.assertEqual(node.data["method"], "file")
        self.assertEqual(node.data["file-format"], "json-lines")
        self.assertEqual(node.data["file-path"], "/metadata/new/metadata_0.jsonl")
        self.assertEqual(paths[0], "/metadata/new/metadata_0.jsonl")

    def test_broker_publishing_nodes_are_not_modified(self):
        """Test that a gvametapublish configured for a broker keeps its settings."""
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="gvametapublish",
                    data={
                        "method": "mqtt",
                        "address": "mqtt-broker:1883",
                        "topic": "vippet/metadata",
                    },
                ),
            ],
            edges=[],
        )

        paths = graph.inject_metadata_file_paths("/metadata/new")

        self.assertEqual(paths, [])
        self.assertEqual(
            graph.nodes[0].data,
            {
                "method": "mqtt",
                "address": "mqtt-broker:1883",
                "topic": "vippet/metadata",
            },
        )

    def test_file_node_still_injected_alongside_broker_node(self):
        """Test that a file publisher is injected while a broker publisher is skipped."""
        graph = Graph(
            nodes=[
                Node(id="0", type="gvametapublish", data={"method": "mqtt"}),
                Node(id="1", type="gvametapublish", data={}),
            ],
            edges=[],
        )

        paths = graph.inject_metadata_file_paths("/metadata/new")

        self.assertEqual(paths, ["/metadata/new/metadata_1.jsonl"])
        self.assertEqual(graph.nodes[0].data["method"], "mqtt")
        self.assertEqual(
            graph.nodes[1].data["file-path"], "/metadata/new/metadata_1.jsonl"
        )

    def test_non_gvametapublish_nodes_are_not_modified(self):
        """Test that nodes of other types are not modified."""
        graph = Graph(
            nodes=[
                Node(id="0", type="fakesrc", data={}),
                Node(id="1", type="gvametaconvert", data={"add-empty-results": "true"}),
                Node(id="2", type="gvametapublish", data={}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
            ],
        )

        graph.inject_metadata_file_paths("/metadata/job/pipeline")

        self.assertEqual(graph.nodes[0].data, {})
        self.assertEqual(graph.nodes[1].data, {"add-empty-results": "true"})
        self.assertEqual(graph.nodes[3].data, {})


class TestApplyStreamIdentifiers(unittest.TestCase):
    """Test cases for Graph.apply_stream_identifiers method."""

    def test_linear_pipeline_names_source_and_sink(self):
        """Source and main-branch sink get deterministic names; stream_id is returned."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "a.mp4"}),
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        result, source_name, sink_name, stream_id = graph.apply_stream_identifiers(1, 2)

        self.assertEqual(source_name, "src_p1_s2")
        self.assertEqual(sink_name, "sink_p1_s2")
        self.assertEqual(stream_id, "src_p1_s2__sink_p1_s2")
        # Source node and main-branch sink node get their `name` set.
        self.assertEqual(result.nodes[0].data.get("name"), "src_p1_s2")
        self.assertEqual(result.nodes[2].data.get("name"), "sink_p1_s2")
        # Intermediate node untouched.
        self.assertNotIn("name", result.nodes[1].data)
        # Original graph is not mutated (deep copy semantics).
        self.assertNotIn("name", graph.nodes[0].data)
        self.assertNotIn("name", graph.nodes[2].data)

    def test_tee_branch_sinks_are_not_renamed(self):
        """Only the main-branch terminal sink is named; tee-branch sinks stay untouched."""
        # Layout:
        #   filesrc -> tee -> queue -> fakesink (MAIN BRANCH; first outgoing edge of tee)
        #                  `-> queue2 -> fakesink2 (TEE BRANCH)
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "a.mp4"}),
                Node(id="1", type="tee", data={"name": "t"}),
                Node(id="2", type="queue", data={}),
                Node(id="3", type="fakesink", data={}),  # main-branch sink
                Node(id="4", type="queue", data={}),
                Node(
                    id="5", type="fakesink", data={"name": "branch_sink"}
                ),  # tee branch
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                # First outgoing edge of the tee = main branch
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                # Second outgoing edge of the tee = tee branch
                Edge(id="3", source="1", target="4"),
                Edge(id="4", source="4", target="5"),
            ],
        )

        result, _, sink_name, _ = graph.apply_stream_identifiers(0, 0)

        # Main-branch sink got the new name.
        main_sink = next(n for n in result.nodes if n.id == "3")
        self.assertEqual(main_sink.data.get("name"), sink_name)

        # Tee-branch sink kept its original name, unchanged.
        tee_sink = next(n for n in result.nodes if n.id == "5")
        self.assertEqual(tee_sink.data.get("name"), "branch_sink")

    def test_output_placeholder_sink_is_not_renamed_in_graph(self):
        """When main terminal is OUTPUT_PLACEHOLDER, no `name` is written to the graph."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "a.mp4"}),
                Node(id="1", type=OUTPUT_PLACEHOLDER, data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
            ],
        )

        result, source_name, sink_name, stream_id = graph.apply_stream_identifiers(0, 0)

        # Source is named, placeholder stays clean.
        self.assertEqual(result.nodes[0].data.get("name"), source_name)
        self.assertNotIn("name", result.nodes[1].data)
        # Sink name is still computed and returned so the caller can inject it
        # into the expanded output subpipeline.
        self.assertEqual(sink_name, "sink_p0_s0")
        self.assertEqual(stream_id, f"{source_name}__{sink_name}")

    def test_names_are_unique_across_streams(self):
        """Different pipeline/stream indices produce different stream_ids."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "a.mp4"}),
                Node(id="1", type="fakesink", data={}),
            ],
            edges=[Edge(id="0", source="0", target="1")],
        )

        seen: set[str] = set()
        for pi in range(2):
            for si in range(3):
                _, _, _, stream_id = graph.apply_stream_identifiers(pi, si)
                self.assertNotIn(stream_id, seen)
                seen.add(stream_id)

        self.assertEqual(len(seen), 6)

    def test_existing_source_name_is_overwritten(self):
        """If source already has a `name`, it is replaced (tracer needs deterministic value)."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"name": "old_src"}),
                Node(id="1", type="fakesink", data={"name": "default_output_sink"}),
            ],
            edges=[Edge(id="0", source="0", target="1")],
        )

        result, source_name, sink_name, _ = graph.apply_stream_identifiers(3, 4)

        self.assertEqual(result.nodes[0].data["name"], source_name)
        self.assertEqual(result.nodes[0].data["name"], "src_p3_s4")
        # The "default_output_sink" marker is overwritten, which is
        # acceptable here because `prepare_main_output_placeholder` is always
        # run first (for stream 0). For other streams, the tracer-unique name
        # is exactly what is expected on the main sink.
        self.assertEqual(result.nodes[1].data["name"], sink_name)
        self.assertEqual(result.nodes[1].data["name"], "sink_p3_s4")

    def test_empty_graph_raises(self):
        """Empty graph cannot produce a source, so the method raises."""
        graph = Graph(nodes=[], edges=[])
        with self.assertRaises(ValueError):
            graph.apply_stream_identifiers(0, 0)

    def test_multiple_start_nodes_picks_smallest_id(self):
        """When multiple sources exist, the smallest id is used, matching to_pipeline_description ordering."""
        # Two independent chains: 0 -> 1 and 2 -> 3
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "a.mp4"}),
                Node(id="1", type="fakesink", data={}),
                Node(id="2", type="filesrc", data={"location": "b.mp4"}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="2", target="3"),
            ],
        )

        result, source_name, sink_name, _ = graph.apply_stream_identifiers(0, 0)

        # Chain that starts at id="0" is the one selected (smallest start id).
        self.assertEqual(result.nodes[0].data.get("name"), source_name)
        self.assertEqual(result.nodes[1].data.get("name"), sink_name)
        # The second chain is left untouched.
        self.assertNotIn("name", result.nodes[2].data)
        self.assertNotIn("name", result.nodes[3].data)

    def test_placeholder_on_non_first_tee_branch_is_selected_as_main_sink(self):
        """
        When the OUTPUT_PLACEHOLDER is on a non-first tee branch
        (e.g. recorder pipelines where the inline branch ends in an
        intermediate splitmuxsink and the user-facing output is on the
        second tee branch), the placeholder — not the inline-branch
        terminal — must be selected as the main sink. Otherwise the
        inline splitmuxsink would receive the stream sink name and the
        caller would then inject the same name into the expanded output
        subpipeline, producing two elements with identical names.
        """
        # Layout:
        #   filesrc -> tee -> queue -> splitmuxsink  (inline / first branch,
        #                                              intermediate recorder)
        #                  `-> queue2 -> OUTPUT_PLACEHOLDER  (second branch,
        #                                                     user-facing output)
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "a.mp4"}),
                Node(id="1", type="tee", data={"name": "t"}),
                Node(id="2", type="queue", data={}),
                Node(
                    id="3",
                    type="splitmuxsink",
                    data={"location": "/tmp/intermediate.mp4"},
                ),
                Node(id="4", type="queue", data={}),
                Node(id="5", type=OUTPUT_PLACEHOLDER, data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                # First outgoing edge of the tee = inline/intermediate branch
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                # Second outgoing edge of the tee = user-facing output branch
                Edge(id="3", source="1", target="4"),
                Edge(id="4", source="4", target="5"),
            ],
        )

        result, source_name, sink_name, _ = graph.apply_stream_identifiers(0, 0)

        # Source is named as usual.
        source = next(n for n in result.nodes if n.id == "0")
        self.assertEqual(source.data.get("name"), source_name)

        # The intermediate splitmuxsink on the inline branch MUST NOT be
        # renamed to the stream sink name.
        splitmux = next(n for n in result.nodes if n.id == "3")
        self.assertNotIn("name", splitmux.data)
        self.assertNotEqual(splitmux.data.get("name"), sink_name)

        # The placeholder stays clean (caller injects the name into the
        # expanded output subpipeline) but is what the returned sink_name
        # refers to.
        placeholder = next(n for n in result.nodes if n.id == "5")
        self.assertEqual(placeholder.type, OUTPUT_PLACEHOLDER)
        self.assertNotIn("name", placeholder.data)
        self.assertEqual(sink_name, "sink_p0_s0")

    def test_multiple_placeholders_raise(self):
        """More than one OUTPUT_PLACEHOLDER is ambiguous and must be rejected."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "a.mp4"}),
                Node(id="1", type="tee", data={"name": "t"}),
                Node(id="2", type=OUTPUT_PLACEHOLDER, data={}),
                Node(id="3", type=OUTPUT_PLACEHOLDER, data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="1", target="3"),
            ],
        )

        with self.assertRaises(ValueError):
            graph.apply_stream_identifiers(0, 0)

    def test_default_output_sink_on_non_first_tee_branch_is_selected(self):
        """
        For streams without OUTPUT_PLACEHOLDER (stream_index > 0 or
        output_mode=disabled), when the user-facing output fakesink is
        marked with `name=default_output_sink` AND sits on a non-first tee
        branch (inline branch terminates at an intermediate splitmuxsink),
        the method must select the `default_output_sink` fakesink — NOT
        the intermediate splitmuxsink on the inline branch.
        """
        # Layout:
        #   filesrc -> tee -> queue -> splitmuxsink      (inline / first branch,
        #                                                  intermediate recorder)
        #                  `-> queue2 -> fakesink        (second branch,
        #                                                  user-facing output)
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "a.mp4"}),
                Node(id="1", type="tee", data={"name": "t"}),
                Node(id="2", type="queue", data={}),
                Node(
                    id="3",
                    type="splitmuxsink",
                    data={"location": "/tmp/intermediate.mp4"},
                ),
                Node(id="4", type="queue", data={}),
                Node(
                    id="5",
                    type="fakesink",
                    data={"name": "default_output_sink"},
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="1", target="4"),
                Edge(id="4", source="4", target="5"),
            ],
        )

        result, _, sink_name, _ = graph.apply_stream_identifiers(0, 1)

        # Main sink = default_output_sink fakesink on the second tee branch.
        main_sink = next(n for n in result.nodes if n.id == "5")
        self.assertEqual(main_sink.data.get("name"), sink_name)

        # Intermediate splitmuxsink keeps its data and is NOT renamed.
        splitmux = next(n for n in result.nodes if n.id == "3")
        self.assertNotIn("name", splitmux.data)
        self.assertEqual(splitmux.data.get("location"), "/tmp/intermediate.mp4")

    def test_multiple_default_output_sinks_raise(self):
        """Two fakesinks named `default_output_sink` are ambiguous and rejected."""
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "a.mp4"}),
                Node(id="1", type="tee", data={"name": "t"}),
                Node(
                    id="2",
                    type="fakesink",
                    data={"name": "default_output_sink"},
                ),
                Node(
                    id="3",
                    type="fakesink",
                    data={"name": "default_output_sink"},
                ),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="1", target="3"),
            ],
        )

        with self.assertRaises(ValueError):
            graph.apply_stream_identifiers(0, 0)

    def test_single_fakesink_without_name_is_selected(self):
        """
        When there is no placeholder and no `default_output_sink` marker
        but exactly one fakesink exists, that fakesink is the main sink
        — mirroring `prepare_main_output_placeholder`'s auto-pick rule.
        """
        # Layout: filesrc -> tee -> queue -> splitmuxsink (inline)
        #                         `-> queue2 -> fakesink (no name)
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "a.mp4"}),
                Node(id="1", type="tee", data={"name": "t"}),
                Node(id="2", type="queue", data={}),
                Node(
                    id="3",
                    type="splitmuxsink",
                    data={"location": "/tmp/intermediate.mp4"},
                ),
                Node(id="4", type="queue", data={}),
                Node(id="5", type="fakesink", data={}),  # unnamed, sole fakesink
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="2", source="2", target="3"),
                Edge(id="3", source="1", target="4"),
                Edge(id="4", source="4", target="5"),
            ],
        )

        result, _, sink_name, _ = graph.apply_stream_identifiers(0, 0)

        # The single fakesink on the second tee branch is chosen.
        main_sink = next(n for n in result.nodes if n.id == "5")
        self.assertEqual(main_sink.data.get("name"), sink_name)

        # Inline splitmuxsink is not renamed.
        splitmux = next(n for n in result.nodes if n.id == "3")
        self.assertNotIn("name", splitmux.data)


# --------------------------------------------------------------------------- #
# Image-set source mapping (simple -> advanced).
# --------------------------------------------------------------------------- #


def _make_image_set_mock(
    name: str = "dorota",
    extension: str = "jpg",
    image_count: int = 40,
    width: int = 2,
):
    """
    Build a mock for ``ImagesManager().get_image_set`` / ``get_location_pattern``.
    ``width`` is the zero-padding width that the location pattern carries
    (``len(str(image_count))``).
    """
    image_set = MagicMock()
    image_set.name = name
    image_set.extension = extension
    image_set.image_count = image_count
    image_set.width = 1280
    image_set.height = 720
    location = f"/images/input/uploaded/{name}/{name}_%0{width}d.{extension}"
    return image_set, location


class TestImageSetSourceMapping(unittest.TestCase):
    """
    Verify that ``apply_simple_view_changes`` rewrites a generic
    ``source`` node with ``kind=image_set`` into a concrete
    ``multifilesrc`` + decoder pair, with the right caps, stop-index and
    edges. The downstream ``apply_looping_modifications`` and
    ``determine_input_codec`` behaviours that depend on the marker flag
    are covered in their own classes below.
    """

    def _make_simple(self, kind, source: str) -> Graph:
        return Graph(
            nodes=[
                Node(id="0", type="source", data={"kind": kind, "source": source}),
                Node(id="2", type="gvadetect", data={"model": "yolo"}),
                Node(id="12", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="2"),
                Edge(id="11", source="2", target="12"),
            ],
        )

    def _make_advanced_with_filesrc(self) -> Graph:
        # Mirrors the kind of advanced graph that ``from_simple_view``
        # produces for a file source (filesrc + decodebin3 + ...).
        return Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "x.mp4"}),
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="gvadetect", data={"model": "yolo"}),
                Node(id="12", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
                Edge(id="11", source="2", target="12"),
            ],
        )

    @patch("graph.ImagesManager")
    def test_jpg_image_set_replaces_filesrc_with_multifilesrc_and_jpegdec(
        self, mock_cls
    ):
        image_set, location = _make_image_set_mock("dorota", "jpg", 40, 2)
        instance = MagicMock()
        instance.get_image_set.return_value = image_set
        instance.get_location_pattern.return_value = location
        mock_cls.return_value = instance

        original_simple = self._make_simple(InputKind.VIDEO, "x.mp4")
        modified_simple = self._make_simple(InputKind.IMAGE_SET, "dorota")
        original_advanced = self._make_advanced_with_filesrc()

        result = Graph.apply_simple_view_changes(
            modified_simple=modified_simple,
            original_simple=original_simple,
            original_advanced=original_advanced,
        )

        # The original source node has been retyped to multifilesrc.
        src = next(n for n in result.nodes if n.id == "0")
        self.assertEqual(src.type, "multifilesrc")
        self.assertEqual(src.data["location"], location)
        self.assertEqual(src.data["index"], "1")
        self.assertEqual(src.data["stop-index"], "40")
        # ``loop`` starts off; ``apply_looping_modifications`` flips it.
        self.assertEqual(src.data["loop"], "false")
        self.assertIn("caps", src.data)
        self.assertTrue(src.data["caps"].startswith("image/jpeg"))
        # Internal marker is present (carries the canonical extension).
        self.assertIn("__image_set", src.data)
        self.assertEqual(src.data["__image_set"], "jpg")

        # A jpegdec node has been inserted right after the source.
        decoder_nodes = [n for n in result.nodes if n.type == "jpegdec"]
        self.assertEqual(len(decoder_nodes), 1)
        decoder = decoder_nodes[0]

        # Edges are rewired so the source flows through the decoder.
        edges_from_source = [e for e in result.edges if e.source == "0"]
        self.assertEqual(len(edges_from_source), 1)
        self.assertEqual(edges_from_source[0].target, decoder.id)

        # The original ``0->1`` edge into decodebin3 has been retargeted
        # to flow out of the new decoder.
        edges_from_decoder = [e for e in result.edges if e.source == decoder.id]
        # The decoder fans out to whatever was downstream of the original source.
        self.assertGreaterEqual(len(edges_from_decoder), 1)

    @patch("graph.ImagesManager")
    def test_png_uses_pngdec_and_image_png_caps(self, mock_cls):
        image_set, location = _make_image_set_mock("imgs", "png", 5, 1)
        instance = MagicMock()
        instance.get_image_set.return_value = image_set
        instance.get_location_pattern.return_value = location
        mock_cls.return_value = instance

        result = Graph.apply_simple_view_changes(
            modified_simple=self._make_simple(InputKind.IMAGE_SET, "imgs"),
            original_simple=self._make_simple(InputKind.VIDEO, "x.mp4"),
            original_advanced=self._make_advanced_with_filesrc(),
        )

        src = next(n for n in result.nodes if n.id == "0")
        self.assertTrue(src.data["caps"].startswith("image/png"))
        self.assertEqual(src.data["__image_set"], "png")
        self.assertTrue(any(n.type == "pngdec" for n in result.nodes))

    @patch("graph.ImagesManager")
    def test_bmp_uses_avdec_bmp(self, mock_cls):
        image_set, location = _make_image_set_mock("b", "bmp", 3, 1)
        instance = MagicMock()
        instance.get_image_set.return_value = image_set
        instance.get_location_pattern.return_value = location
        mock_cls.return_value = instance

        result = Graph.apply_simple_view_changes(
            modified_simple=self._make_simple(InputKind.IMAGE_SET, "b"),
            original_simple=self._make_simple(InputKind.VIDEO, "x.mp4"),
            original_advanced=self._make_advanced_with_filesrc(),
        )
        self.assertTrue(any(n.type == "avdec_bmp" for n in result.nodes))
        src = next(n for n in result.nodes if n.id == "0")
        self.assertTrue(src.data["caps"].startswith("image/bmp"))

    @patch("graph.ImagesManager")
    def test_tif_uses_avdec_tiff(self, mock_cls):
        image_set, location = _make_image_set_mock("t", "tif", 3, 1)
        instance = MagicMock()
        instance.get_image_set.return_value = image_set
        instance.get_location_pattern.return_value = location
        mock_cls.return_value = instance

        result = Graph.apply_simple_view_changes(
            modified_simple=self._make_simple(InputKind.IMAGE_SET, "t"),
            original_simple=self._make_simple(InputKind.VIDEO, "x.mp4"),
            original_advanced=self._make_advanced_with_filesrc(),
        )
        self.assertTrue(any(n.type == "avdec_tiff" for n in result.nodes))
        src = next(n for n in result.nodes if n.id == "0")
        self.assertTrue(src.data["caps"].startswith("image/tiff"))

    @patch("graph.ImagesManager")
    def test_unknown_image_set_raises(self, mock_cls):
        instance = MagicMock()
        instance.get_image_set.return_value = None
        mock_cls.return_value = instance

        with self.assertRaises(ValueError) as cm:
            Graph.apply_simple_view_changes(
                modified_simple=self._make_simple(InputKind.IMAGE_SET, "missing"),
                original_simple=self._make_simple(InputKind.VIDEO, "x.mp4"),
                original_advanced=self._make_advanced_with_filesrc(),
            )
        self.assertIn("Unknown image set", str(cm.exception))

    @patch("graph.ImagesManager")
    def test_missing_location_pattern_raises(self, mock_cls):
        image_set, _ = _make_image_set_mock("dorota", "jpg", 40, 2)
        instance = MagicMock()
        instance.get_image_set.return_value = image_set
        instance.get_location_pattern.return_value = None
        mock_cls.return_value = instance

        with self.assertRaises(ValueError) as cm:
            Graph.apply_simple_view_changes(
                modified_simple=self._make_simple(InputKind.IMAGE_SET, "dorota"),
                original_simple=self._make_simple(InputKind.VIDEO, "x.mp4"),
                original_advanced=self._make_advanced_with_filesrc(),
            )
        self.assertIn("location pattern", str(cm.exception))


# --------------------------------------------------------------------------- #
# Looping behaviour for image-set sources.
# --------------------------------------------------------------------------- #


class TestApplyLoopingImageSet(unittest.TestCase):
    """
    Image-set ``multifilesrc`` nodes only need ``loop=true``; the TS
    dance and demuxer rewrites that apply to file sources must be
    skipped. Marker flag presence (``__image_set``) is what selects
    the lightweight branch.
    """

    def test_image_set_node_only_flips_loop_to_true(self):
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesrc",
                    data={
                        "location": "/images/input/uploaded/x/x_%01d.jpg",
                        "index": "1",
                        "stop-index": "5",
                        "loop": "false",
                        "caps": "image/jpeg,framerate=30/1",
                        "__image_set": "jpg",
                    },
                ),
                Node(id="1", type="jpegdec", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        # ``apply_looping_modifications`` instantiates VideosManager
        # eagerly even though the image-set branch does not use it. We
        # mock the class to keep the test independent of the videos
        # filesystem layout.
        with patch("graph.VideosManager"):
            result = graph.apply_looping_modifications()

        src = result.nodes[0]
        self.assertEqual(src.type, "multifilesrc")
        self.assertEqual(src.data["loop"], "true")
        # Location pattern must stay intact - no TS conversion.
        self.assertEqual(src.data["location"], "/images/input/uploaded/x/x_%01d.jpg")
        self.assertEqual(src.data["stop-index"], "5")
        # No TS demuxer was inserted - the decoder is preserved as-is.
        self.assertEqual(result.nodes[1].type, "jpegdec")

    def test_image_set_node_skips_ts_resolution(self):
        """
        For an image-set ``multifilesrc`` node, no per-node ``get_ts_path``
        call is issued - the marker flag short-circuits the pass before
        the TS dance kicks in. Other VideosManager methods may still be
        touched at construction time, so we only assert the per-node
        helpers are not invoked.
        """
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesrc",
                    data={
                        "location": "/images/input/uploaded/x/x_%01d.png",
                        "index": "1",
                        "stop-index": "3",
                        "loop": "false",
                        "caps": "image/png,framerate=30/1",
                        "__image_set": "png",
                    },
                ),
                Node(id="1", type="pngdec", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        with patch("graph.VideosManager") as mock_videos_cls:
            instance = MagicMock()
            mock_videos_cls.return_value = instance
            result = graph.apply_looping_modifications()

        # The image-set branch must NOT consult per-node TS helpers.
        instance.get_ts_path.assert_not_called()
        instance.ensure_ts_file.assert_not_called()
        self.assertEqual(result.nodes[0].data["loop"], "true")


# --------------------------------------------------------------------------- #
# determine_input_codec for image-set sources.
# --------------------------------------------------------------------------- #


class TestDetermineInputCodecImageSet(unittest.TestCase):
    def _graph_with(self, ext: str) -> Graph:
        return Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesrc",
                    data={
                        "location": f"/images/input/uploaded/x/x_%01d.{ext}",
                        "index": "1",
                        "stop-index": "1",
                        "loop": "false",
                        "caps": f"image/{ext},framerate=30/1",
                        "__image_set": ext,
                    },
                ),
                Node(id="1", type="fakesink", data={}),
            ],
            edges=[Edge(id="0", source="0", target="1")],
        )

    def test_jpg(self):
        self.assertEqual(self._graph_with("jpg").determine_input_codec(), "jpg")

    def test_png(self):
        self.assertEqual(self._graph_with("png").determine_input_codec(), "png")

    def test_empty_marker_returns_none(self):
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesrc",
                    data={
                        "location": "/foo/bar_%01d.jpg",
                        "__image_set": "",
                    },
                ),
                Node(id="1", type="fakesink", data={}),
            ],
            edges=[Edge(id="0", source="0", target="1")],
        )
        self.assertIsNone(graph.determine_input_codec())


# --------------------------------------------------------------------------- #
# _input_video_name_to_path: absolute paths bypass.
# --------------------------------------------------------------------------- #


class TestInputVideoNameToPathAbsoluteBypass(unittest.TestCase):
    """
    Image-set ``multifilesrc`` nodes carry an absolute location pattern
    (``/images/input/uploaded/.../x_%02d.jpg``) that must be passed to
    GStreamer untouched. The video-name → path mapping has to detect
    absolute paths and skip them; any other behaviour breaks the
    image-set pipeline.
    """

    @patch("graph.VideosManager")
    def test_absolute_location_is_left_untouched(self, mock_videos_cls):
        from graph import _input_video_name_to_path

        nodes = [
            Node(
                id="0",
                type="multifilesrc",
                data={"location": "/images/input/uploaded/dorota/dorota_%02d.jpg"},
            )
        ]
        _input_video_name_to_path(nodes)

        # The mapping must not be invoked for absolute paths.
        mock_videos_cls.assert_not_called()
        self.assertEqual(
            nodes[0].data["location"],
            "/images/input/uploaded/dorota/dorota_%02d.jpg",
        )

    @patch("graph.VideosManager")
    def test_relative_filename_still_resolved_through_videos_manager(
        self, mock_videos_cls
    ):
        from graph import _input_video_name_to_path

        instance = MagicMock()
        instance.get_video_path.return_value = "/videos/input/uploaded/foo.mp4"
        mock_videos_cls.return_value = instance

        nodes = [Node(id="0", type="filesrc", data={"location": "foo.mp4"})]
        _input_video_name_to_path(nodes)

        instance.get_video_path.assert_called_once_with("foo.mp4")
        self.assertEqual(nodes[0].data["location"], "/videos/input/uploaded/foo.mp4")

    @patch("graph.VideosManager")
    def test_missing_video_raises_clear_error(self, mock_videos_cls):
        from graph import _input_video_name_to_path

        mock_videos_cls.return_value.get_video_path.return_value = None

        nodes = [Node(id="0", type="filesrc", data={"location": "people.mp4"})]
        with self.assertRaises(ValueError) as cm:
            _input_video_name_to_path(nodes)

        self.assertIn("Input video 'people.mp4' is not available", str(cm.exception))
        self.assertIn("Videos page", str(cm.exception))


class TestInputVideoPathToDisplayNameMissingVideo(unittest.TestCase):
    @patch("graph.VideosManager")
    def test_missing_filesrc_video_keeps_filename(self, mock_videos_cls):
        from graph import _input_video_path_to_display_name

        mock_videos_cls.return_value.get_video_filename.return_value = None

        nodes = [
            Node(id="0", type="filesrc", data={"location": "/videos/input/people.mp4"})
        ]
        _input_video_path_to_display_name(nodes)

        self.assertEqual(nodes[0].data["location"], "people.mp4")

    @patch("graph.VideosManager")
    def test_missing_non_filesrc_video_is_cleared(self, mock_videos_cls):
        from graph import _input_video_path_to_display_name

        mock_videos_cls.return_value.get_video_filename.return_value = None

        nodes = [
            Node(
                id="0",
                type="multifilesrc",
                data={"location": "/videos/input/people.mp4"},
            )
        ]
        _input_video_path_to_display_name(nodes)

        self.assertEqual(nodes[0].data["location"], "")


# --------------------------------------------------------------------------- #
# _prepare_generic_input: image-set multifilesrc round-trip back to source.
# --------------------------------------------------------------------------- #


class TestPrepareGenericInputImageSet(unittest.TestCase):
    """
    Verify that ``_prepare_generic_input`` (advanced -> simple) emits a
    ``source`` node with ``kind=image_set`` for ``multifilesrc`` nodes
    that were originally produced from an image-set source. Without
    this, the simple view would lose the image-set kind on round-trip
    and reload the pipeline as a regular file source.
    """

    def test_image_set_multifilesrc_becomes_image_set_source(self) -> None:
        from graph import _IMAGE_SET_NODE_FLAG, InputKind, _prepare_generic_input

        node = Node(
            id="0",
            type="multifilesrc",
            data={
                "location": "/images/input/uploaded/dorota/dorota_%02d.jpg",
                "index": "1",
                "stop-index": "40",
                "loop": "false",
                "caps": "image/jpeg,framerate=30/1",
                _IMAGE_SET_NODE_FLAG: "jpg",
            },
        )

        _prepare_generic_input([node])

        self.assertEqual(node.type, "source")
        self.assertEqual(node.data["kind"], InputKind.IMAGE_SET)
        self.assertEqual(node.data["source"], "dorota")
        # Internal marker must not leak into the simple view.
        self.assertNotIn(_IMAGE_SET_NODE_FLAG, node.data)
        self.assertNotIn("location", node.data)

    def test_plain_multifilesrc_still_becomes_file_source(self) -> None:
        from graph import InputKind, _prepare_generic_input

        node = Node(
            id="0",
            type="multifilesrc",
            data={"location": "loop.mp4"},
        )

        _prepare_generic_input([node])

        self.assertEqual(node.type, "source")
        self.assertEqual(node.data["kind"], InputKind.VIDEO)
        self.assertEqual(node.data["source"], "loop.mp4")


class TestApplyDecodebin3ReplacementImageSet(unittest.TestCase):
    """
    Image-set graphs already inject a dedicated image decoder
    (``jpegdec``/``pngdec``/...) right after ``multifilesrc``. The codec
    string returned by ``determine_input_codec`` is the image extension
    (e.g. ``"jpg"``), which is intentionally not a known video codec.
    ``apply_decodebin3_replacement`` must:

    * never emit "Unknown codec" / "Cannot find decoder" warnings for
      these graphs;
    * prune a redundant ``decodebin3`` sitting after the image decoder
      (it is a no-op once a dedicated image decoder is in place);
    * for GPU/NPU targets, ensure frames reach inference plugins in VA
      memory - either by swapping the software decoder for a VA decoder
      (``vajpegdec``) if available, or by inserting a ``vapostproc``
      element after the software decoder otherwise.
    """

    def _build_graph(self, extension: str = "jpg") -> Graph:
        decoder_type = {
            "jpg": "jpegdec",
            "png": "pngdec",
            "bmp": "avdec_bmp",
            "tif": "avdec_tiff",
        }[extension]
        return Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesrc",
                    data={
                        "location": f"/images/input/uploaded/x/x_%02d.{extension}",
                        "index": "1",
                        "stop-index": "5",
                        "loop": "false",
                        "caps": f"image/{extension},framerate=30/1",
                        "__image_set": extension,
                    },
                ),
                Node(id="13", type=decoder_type, data={}),
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="14", source="0", target="13"),
                Edge(id="0", source="13", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

    def _capture_warnings(self):
        return self.assertLogs("graph", level="WARNING")

    def test_cpu_target_prunes_decodebin3_and_emits_no_warnings(self) -> None:
        graph = self._build_graph()

        with self._capture_warnings() as cm:
            import logging as _logging

            _logging.getLogger("graph").warning("sentinel")
            result = graph.apply_decodebin3_replacement(
                codec="jpg", target_device="CPU"
            )

        warnings_emitted = [
            r.getMessage() for r in cm.records if r.levelname == "WARNING"
        ]
        self.assertEqual(warnings_emitted, ["sentinel"])

        # decodebin3 must be gone; the CPU adaptation also injects a
        # ``videoconvert ! video/x-raw,format=I420`` bridge right after
        # the software image decoder so every downstream DLStreamer
        # plugin negotiates a single, uniform raw-video format.
        types_in_order = [n.type for n in result.nodes]
        self.assertNotIn("decodebin3", types_in_order)
        self.assertEqual(
            types_in_order,
            ["multifilesrc", "jpegdec", "videoconvert", "video/x-raw", "fakesink"],
        )

        # The I420 caps node is what now feeds fakesink; the
        # ``videoconvert`` sits between jpegdec and the caps node.
        videoconvert_id = next(n.id for n in result.nodes if n.type == "videoconvert")
        caps_node = next(
            n
            for n in result.nodes
            if n.type == "video/x-raw" and n.data.get("format") == "I420"
        )
        edges = [(e.source, e.target) for e in result.edges]
        self.assertIn(("0", "13"), edges)
        self.assertIn(("13", videoconvert_id), edges)
        self.assertIn((videoconvert_id, caps_node.id), edges)
        self.assertIn((caps_node.id, "2"), edges)
        # No edge to the pruned decodebin3 (id="1") should remain.
        self.assertNotIn(("13", "1"), edges)
        self.assertNotIn(("1", "2"), edges)

    def test_gpu_target_keeps_software_jpegdec_and_inserts_vapostproc_va_pair(
        self,
    ) -> None:
        """
        VA image decoders (``vajpegdec`` and friends) are
        deliberately NOT swapped in for image-set GPU targets.
        Empirical testing on real Intel GPUs (Battlemage / Arc)
        showed that ``vajpegdec`` rejects perfectly valid JPEGs at
        runtime with ``subclass failed to handle new picture``.
        Software ``jpegdec`` + ``vapostproc`` + caps
        ``video/x-raw(memory:VAMemory),format=NV12`` is more
        compatible and gives the same end-to-end VA memory delivery
        to ``gvadetect`` / ``gvaclassify``.
        """
        graph = self._build_graph("jpg")

        # Even though vajpegdec is registered, we must not use it.
        fake_inspector = MagicMock()
        fake_inspector.elements = [
            ("va", "vajpegdec", "VA-API JPEG Decoder"),
            ("jpeg", "jpegdec", "JPEG image decoder"),
        ]
        with patch("explore.GstInspector", return_value=fake_inspector):
            result = graph.apply_decodebin3_replacement(
                codec="jpg", target_device="GPU"
            )

        types_in_order = [n.type for n in result.nodes]
        self.assertIn("jpegdec", types_in_order)
        self.assertNotIn("vajpegdec", types_in_order)
        # vapostproc + VAMemory caps inserted right after the decoder.
        self.assertIn("vapostproc", types_in_order)
        self.assertIn("video/x-raw(memory:VAMemory)", types_in_order)
        nv12_caps = [
            n
            for n in result.nodes
            if n.type == "video/x-raw(memory:VAMemory)"
            and str(n.data.get("format", "")).upper() == "NV12"
        ]
        self.assertEqual(len(nv12_caps), 1)
        # decodebin3 pruned.
        self.assertNotIn("decodebin3", types_in_order)

    def test_gpu_target_inserts_vapostproc_when_no_va_decoder(self) -> None:
        # PNG has no VA decoder in stock GStreamer, so the upgrade path
        # must insert vapostproc + VAMemory NV12 caps after the
        # software decoder. ``pngdec`` emits RGB in system memory, so
        # the upgrade path also interposes a ``videoconvert !
        # video/x-raw,format=NV12`` bridge between ``pngdec`` and
        # ``vapostproc`` (some Intel GPU drivers fail to negotiate a
        # direct RGB-sysmem -> VAMemory-NV12 link, observed on BMG).
        graph = self._build_graph("png")

        fake_inspector = MagicMock()
        fake_inspector.elements = [
            ("png", "pngdec", "PNG image decoder"),
        ]
        with patch("explore.GstInspector", return_value=fake_inspector):
            result = graph.apply_decodebin3_replacement(
                codec="png", target_device="GPU"
            )

        types_in_order = [n.type for n in result.nodes]
        # Software pngdec kept.
        self.assertIn("pngdec", types_in_order)
        # Sysmem NV12 bridge + VA upload stage inserted in order.
        self.assertIn("videoconvert", types_in_order)
        self.assertIn("video/x-raw", types_in_order)
        self.assertIn("vapostproc", types_in_order)
        self.assertIn("video/x-raw(memory:VAMemory)", types_in_order)
        idx_pngdec = types_in_order.index("pngdec")
        idx_videoconvert = types_in_order.index("videoconvert")
        idx_sysmem_caps = types_in_order.index("video/x-raw")
        idx_vapostproc = types_in_order.index("vapostproc")
        idx_caps = types_in_order.index("video/x-raw(memory:VAMemory)")
        self.assertEqual(idx_videoconvert, idx_pngdec + 1)
        self.assertEqual(idx_sysmem_caps, idx_videoconvert + 1)
        self.assertEqual(idx_vapostproc, idx_sysmem_caps + 1)
        self.assertEqual(idx_caps, idx_vapostproc + 1)
        # decodebin3 pruned.
        self.assertNotIn("decodebin3", types_in_order)

        # Connectivity: pngdec -> videoconvert -> sysmem-caps ->
        # vapostproc -> VAMemory-caps -> fakesink.
        edges = [(e.source, e.target) for e in result.edges]
        pngdec_id = next(n.id for n in result.nodes if n.type == "pngdec")
        videoconvert_id = next(n.id for n in result.nodes if n.type == "videoconvert")
        sysmem_caps_id = next(n.id for n in result.nodes if n.type == "video/x-raw")
        vapostproc_id = next(n.id for n in result.nodes if n.type == "vapostproc")
        caps_id = next(
            n.id for n in result.nodes if n.type == "video/x-raw(memory:VAMemory)"
        )
        fakesink_id = next(n.id for n in result.nodes if n.type == "fakesink")
        self.assertIn((pngdec_id, videoconvert_id), edges)
        self.assertIn((videoconvert_id, sysmem_caps_id), edges)
        self.assertIn((sysmem_caps_id, vapostproc_id), edges)
        self.assertIn((vapostproc_id, caps_id), edges)
        self.assertIn((caps_id, fakesink_id), edges)

    def test_npu_target_is_treated_like_gpu(self) -> None:
        graph = self._build_graph("jpg")

        fake_inspector = MagicMock()
        fake_inspector.elements = [
            ("va", "vajpegdec", "VA-API JPEG Decoder"),
            ("jpeg", "jpegdec", "JPEG image decoder"),
        ]
        with patch("explore.GstInspector", return_value=fake_inspector):
            result = graph.apply_decodebin3_replacement(
                codec="jpg", target_device="NPU"
            )

        types_in_order = [n.type for n in result.nodes]
        # Same behaviour as GPU: software jpegdec kept, vapostproc +
        # VAMemory NV12 caps inserted.
        self.assertIn("jpegdec", types_in_order)
        self.assertNotIn("vajpegdec", types_in_order)
        self.assertIn("vapostproc", types_in_order)
        self.assertIn("video/x-raw(memory:VAMemory)", types_in_order)

    def test_gpu_target_promotes_injected_videoconvert_nv12_pair_to_va_aware(
        self,
    ) -> None:
        """
        On GPU/NPU, ``_adapt_image_set_video_pipeline`` no longer
        injects a CPU-only ``videoconvert ! NV12`` pair, so the
        upgrade path always inserts a fresh
        ``vapostproc ! video/x-raw(memory:VAMemory),format=NV12``
        pair right after the software image decoder. Any pre-existing
        ``videoconvert ! NV12`` pair downstream is left untouched
        (NV12-only DLStreamer consumers like ``gvamotiondetect`` accept
        VAMemory NV12 directly, so the conversion is a harmless
        no-op).
        """
        # Build a graph that pretends a legacy adapter produced
        # ``multifilesrc -> jpegdec -> videoconvert -> caps NV12 ->
        # gvamotiondetect -> fakesink``. The new upgrade path should
        # insert ``vapostproc ! VAMemory NV12`` between jpegdec and
        # videoconvert.
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesrc",
                    data={
                        "location": "/images/input/uploaded/x/x_%02d.jpg",
                        "index": "1",
                        "stop-index": "5",
                        "loop": "false",
                        "caps": "image/jpeg,framerate=30/1",
                        "__image_set": "jpg",
                    },
                ),
                Node(id="1", type="jpegdec", data={}),
                Node(id="2", type="videoconvert", data={}),
                Node(
                    id="3",
                    type="video/x-raw",
                    data={"__node_kind": "caps", "format": "NV12"},
                ),
                Node(id="4", type="gvamotiondetect", data={}),
                Node(id="5", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="e0", source="0", target="1"),
                Edge(id="e1", source="1", target="2"),
                Edge(id="e2", source="2", target="3"),
                Edge(id="e3", source="3", target="4"),
                Edge(id="e4", source="4", target="5"),
            ],
        )

        fake_inspector = MagicMock()
        fake_inspector.elements = [
            ("va", "vajpegdec", "VA-API JPEG Decoder"),
        ]
        with patch("explore.GstInspector", return_value=fake_inspector):
            graph._upgrade_image_set_for_va_memory("GPU")

        types_by_id = {n.id: n.type for n in graph.nodes}
        # Software decoder kept (VA decoder swap is intentionally not
        # performed any more - empirically broken on real Intel GPUs).
        self.assertEqual(types_by_id["1"], "jpegdec")
        # Pre-existing legacy videoconvert + NV12 caps are NOT
        # promoted - the new model only promotes caps directly behind
        # a ``vapostproc``. They stay as they are.
        self.assertEqual(types_by_id["2"], "videoconvert")
        self.assertEqual(types_by_id["3"], "video/x-raw")
        # Exactly one fresh vapostproc was inserted right after jpegdec
        # by step 3 of the upgrade.
        vapostproc_nodes = [n for n in graph.nodes if n.type == "vapostproc"]
        self.assertEqual(len(vapostproc_nodes), 1)
        # The new vapostproc is followed by a VAMemory NV12 caps node.
        edges_from = {}
        for e in graph.edges:
            edges_from.setdefault(e.source, []).append(e.target)
        vp_id = vapostproc_nodes[0].id
        nxt = edges_from[vp_id][0]
        nxt_node = next(n for n in graph.nodes if n.id == nxt)
        self.assertEqual(nxt_node.type, "video/x-raw(memory:VAMemory)")
        self.assertEqual(nxt_node.data.get("format"), "NV12")
        # And the new pair sits between jpegdec and videoconvert.
        self.assertEqual(edges_from["1"], [vp_id])
        self.assertEqual(edges_from[nxt], ["2"])

    def test_cpu_target_does_not_promote_injected_nv12_pair(self) -> None:
        """
        On CPU we do not want VA memory; the legacy
        ``videoconvert ! video/x-raw,format=NV12`` pair must be left
        untouched and no ``vapostproc`` may be inserted.
        """
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesrc",
                    data={
                        "location": "/images/input/uploaded/x/x_%02d.jpg",
                        "index": "1",
                        "stop-index": "5",
                        "loop": "false",
                        "caps": "image/jpeg,framerate=30/1",
                        "__image_set": "jpg",
                    },
                ),
                Node(id="1", type="jpegdec", data={}),
                Node(id="2", type="videoconvert", data={}),
                Node(
                    id="3",
                    type="video/x-raw",
                    data={"__node_kind": "caps", "format": "NV12"},
                ),
                Node(id="4", type="gvamotiondetect", data={}),
                Node(id="5", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="e0", source="0", target="1"),
                Edge(id="e1", source="1", target="2"),
                Edge(id="e2", source="2", target="3"),
                Edge(id="e3", source="3", target="4"),
                Edge(id="e4", source="4", target="5"),
            ],
        )

        graph._upgrade_image_set_for_va_memory("CPU")

        types_by_id = {n.id: n.type for n in graph.nodes}
        self.assertEqual(types_by_id["1"], "jpegdec")
        self.assertEqual(types_by_id["2"], "videoconvert")
        self.assertEqual(types_by_id["3"], "video/x-raw")
        self.assertNotIn("vapostproc", [n.type for n in graph.nodes])

    def test_gpu_target_inserts_vapostproc_even_when_decodebin3_sits_between_decoder_and_pair(
        self,
    ) -> None:
        """
        Regression: in real graphs coming from the UI the chain after
        ``_adapt_image_set_video_pipeline`` may look like

            multifilesrc -> jpegdec -> decodebin3 -> videoconvert ->
            video/x-raw,format=NV12 -> gvamotiondetect -> ...

        The upgrade path must:
            * keep the software image decoder (VA decoder swap is no
              longer attempted - empirically broken on real Intel
              GPUs),
            * prune the redundant ``decodebin3`` (step 2),
            * insert a fresh ``vapostproc ! VAMemory NV12`` pair right
              after the decoder (step 3), regardless of any leftover
              ``videoconvert ! NV12`` further downstream.
        """
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesrc",
                    data={
                        "location": "/images/input/uploaded/x/x_%02d.jpg",
                        "index": "1",
                        "stop-index": "5",
                        "loop": "false",
                        "caps": "image/jpeg,framerate=30/1",
                        "__image_set": "jpg",
                    },
                ),
                Node(id="1", type="jpegdec", data={}),
                Node(id="2", type="decodebin3", data={}),
                Node(id="3", type="videoconvert", data={}),
                Node(
                    id="4",
                    type="video/x-raw",
                    data={"__node_kind": "caps", "format": "NV12"},
                ),
                Node(id="5", type="gvamotiondetect", data={}),
                Node(id="6", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="e0", source="0", target="1"),
                Edge(id="e1", source="1", target="2"),
                Edge(id="e2", source="2", target="3"),
                Edge(id="e3", source="3", target="4"),
                Edge(id="e4", source="4", target="5"),
                Edge(id="e5", source="5", target="6"),
            ],
        )

        fake_inspector = MagicMock()
        fake_inspector.elements = [
            ("va", "vajpegdec", "VA-API JPEG Decoder"),
        ]
        with patch("explore.GstInspector", return_value=fake_inspector):
            graph._upgrade_image_set_for_va_memory("GPU")

        types_by_id = {n.id: n.type for n in graph.nodes}
        # VA decoder swap is no longer attempted.
        self.assertEqual(types_by_id["1"], "jpegdec")
        # decodebin3 was pruned by step 2.
        self.assertNotIn("decodebin3", [n.type for n in graph.nodes])
        # Exactly one fresh vapostproc was inserted right after jpegdec.
        vapostproc_nodes = [n for n in graph.nodes if n.type == "vapostproc"]
        self.assertEqual(len(vapostproc_nodes), 1)
        # The new vapostproc is followed by a VAMemory NV12 caps node.
        edges_from = {}
        for e in graph.edges:
            edges_from.setdefault(e.source, []).append(e.target)
        vp_id = vapostproc_nodes[0].id
        nxt = edges_from[vp_id][0]
        nxt_node = next(n for n in graph.nodes if n.id == nxt)
        self.assertEqual(nxt_node.type, "video/x-raw(memory:VAMemory)")
        self.assertEqual(nxt_node.data.get("format"), "NV12")
        # The legacy videoconvert + NV12 caps stay as-is downstream.
        self.assertEqual(types_by_id["3"], "videoconvert")
        self.assertEqual(types_by_id["4"], "video/x-raw")

    def test_gpu_target_swaps_software_h264_encoder_for_va_encoder(self) -> None:
        """
        Software H264 encoders (``openh264enc``/``x264enc``) cannot
        accept ``video/x-raw(memory:VAMemory)`` nor NV12 in system
        memory, which makes them incompatible with the all-VA
        inference chain we build for image-set + GPU. The upgrade
        path must swap them for an available VA H264 encoder.
        """
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesrc",
                    data={"__image_set": "jpg", "location": "x"},
                ),
                Node(id="1", type="jpegdec", data={}),
                Node(
                    id="2",
                    type="openh264enc bitrate=16000000 complexity=low",
                    data={},
                ),
                Node(id="3", type="h264parse", data={}),
                Node(id="4", type="mp4mux", data={}),
                Node(
                    id="5",
                    type="filesink",
                    data={"location": "/tmp/out.mp4"},
                ),
            ],
            edges=[
                Edge(id="e0", source="0", target="1"),
                Edge(id="e1", source="1", target="2"),
                Edge(id="e2", source="2", target="3"),
                Edge(id="e3", source="3", target="4"),
                Edge(id="e4", source="4", target="5"),
            ],
        )

        fake_inspector = MagicMock()
        fake_inspector.elements = [
            ("va", "vah264lpenc", "VA-API low-power H264 encoder"),
            ("va", "vah264enc", "VA-API H264 encoder"),
        ]
        with patch("explore.GstInspector", return_value=fake_inspector):
            graph._upgrade_image_set_for_va_memory("GPU")

        types_by_id = {n.id: n.type for n in graph.nodes}
        # Low-power VA encoder preferred; inline properties dropped
        # because the VA encoders use a different property surface.
        self.assertEqual(types_by_id["2"], "vah264lpenc")
        encoder_node = next(n for n in graph.nodes if n.id == "2")
        self.assertEqual(encoder_node.data, {})

    def test_cpu_target_keeps_software_h264_encoder(self) -> None:
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesrc",
                    data={"__image_set": "jpg", "location": "x"},
                ),
                Node(id="1", type="jpegdec", data={}),
                Node(
                    id="2",
                    type="openh264enc bitrate=16000000 complexity=low",
                    data={},
                ),
                Node(
                    id="3",
                    type="filesink",
                    data={"location": "/tmp/out.mp4"},
                ),
            ],
            edges=[
                Edge(id="e0", source="0", target="1"),
                Edge(id="e1", source="1", target="2"),
                Edge(id="e2", source="2", target="3"),
            ],
        )

        graph._upgrade_image_set_for_va_memory("CPU")

        types_by_id = {n.id: n.type for n in graph.nodes}
        # On CPU we keep the software encoder unchanged.
        self.assertEqual(
            types_by_id["2"], "openh264enc bitrate=16000000 complexity=low"
        )

    def test_gpu_target_keeps_software_h264_encoder_when_no_va_encoder_available(
        self,
    ) -> None:
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesrc",
                    data={"__image_set": "jpg", "location": "x"},
                ),
                Node(id="1", type="jpegdec", data={}),
                Node(id="2", type="openh264enc", data={}),
                Node(
                    id="3",
                    type="filesink",
                    data={"location": "/tmp/out.mp4"},
                ),
            ],
            edges=[
                Edge(id="e0", source="0", target="1"),
                Edge(id="e1", source="1", target="2"),
                Edge(id="e2", source="2", target="3"),
            ],
        )

        # No VA encoder registered.
        fake_inspector = MagicMock()
        fake_inspector.elements = [
            ("openh264", "openh264enc", "OpenH264 encoder"),
        ]
        with patch("explore.GstInspector", return_value=fake_inspector):
            graph._upgrade_image_set_for_va_memory("GPU")

        # Encoder unchanged - we never break a working pipeline by
        # removing the only available encoder.
        types_by_id = {n.id: n.type for n in graph.nodes}
        self.assertEqual(types_by_id["2"], "openh264enc")

    def test_gpu_target_swaps_software_h264_encoders_in_both_tee_branches(
        self,
    ) -> None:
        """
        Smart NVR has a tee that fans out to two branches, each
        ending with an ``openh264enc``. Both must be swapped to a
        VA encoder when the target is GPU.
        """
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesrc",
                    data={"__image_set": "jpg", "location": "x"},
                ),
                Node(id="1", type="jpegdec", data={}),
                Node(id="2", type="tee", data={"name": "t0"}),
                Node(id="3", type="queue", data={}),
                Node(
                    id="4",
                    type="openh264enc bitrate=16000000 complexity=low",
                    data={},
                ),
                Node(id="5", type="filesink", data={"location": "/tmp/a.mp4"}),
                Node(id="6", type="queue", data={}),
                Node(id="7", type="openh264enc", data={}),
                Node(id="8", type="filesink", data={"location": "/tmp/b.mp4"}),
            ],
            edges=[
                Edge(id="e0", source="0", target="1"),
                Edge(id="e1", source="1", target="2"),
                Edge(id="e2", source="2", target="3"),
                Edge(id="e3", source="3", target="4"),
                Edge(id="e4", source="4", target="5"),
                Edge(id="e5", source="2", target="6"),
                Edge(id="e6", source="6", target="7"),
                Edge(id="e7", source="7", target="8"),
            ],
        )

        fake_inspector = MagicMock()
        fake_inspector.elements = [
            ("va", "vah264lpenc", "VA-API low-power H264 encoder"),
        ]
        with patch("explore.GstInspector", return_value=fake_inspector):
            graph._upgrade_image_set_for_va_memory("GPU")

        types_by_id = {n.id: n.type for n in graph.nodes}
        self.assertEqual(types_by_id["4"], "vah264lpenc")
        self.assertEqual(types_by_id["7"], "vah264lpenc")


class TestAdaptImageSetVideoPipeline(unittest.TestCase):
    """
    Verify that video-centric template elements (parsebin, video
    decoders, container sinks) are rewritten into raw-video-friendly
    form when the source is an image-set (multifilesrc + image
    decoder), so that templates such as Smart NVR can run with
    image-set inputs.
    """

    def _smart_nvr_like_graph(self) -> Graph:
        """
        Build a minimal graph that mimics the Smart NVR CPU template
        after image-set source substitution:

            multifilesrc -> jpegdec -> parsebin -> tee
                            tee. -> queue -> splitmuxsink (recorder)
                            tee. -> queue -> avdec_h264 -> capsfilter
                                  -> gvafpscounter -> fakesink (inference)
        """
        return Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesrc",
                    data={"__image_set": "jpg", "location": "x"},
                ),
                Node(id="1", type="jpegdec", data={}),
                Node(id="2", type="parsebin", data={}),
                Node(id="3", type="tee", data={"name": "t0"}),
                Node(id="4", type="queue", data={}),
                Node(
                    id="5",
                    type="splitmuxsink",
                    data={"location": "/tmp/out_%03d.mp4"},
                ),
                Node(id="6", type="queue", data={}),
                Node(id="7", type="avdec_h264", data={}),
                Node(id="8", type="capsfilter", data={"caps": "video/x-raw"}),
                Node(id="9", type="gvafpscounter", data={}),
                Node(id="10", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="e0", source="0", target="1"),
                Edge(id="e1", source="1", target="2"),
                Edge(id="e2", source="2", target="3"),
                Edge(id="e3", source="3", target="4"),
                Edge(id="e4", source="4", target="5"),
                Edge(id="e5", source="3", target="6"),
                Edge(id="e6", source="6", target="7"),
                Edge(id="e7", source="7", target="8"),
                Edge(id="e8", source="8", target="9"),
                Edge(id="e9", source="9", target="10"),
            ],
        )

    def test_parsebin_and_avdec_h264_replaced_by_identity(self) -> None:
        graph = self._smart_nvr_like_graph()

        # No encoder available in this test environment - we only
        # care about the parser/decoder rewriting here.
        with patch("video_encoder.VideoEncoder._select_element", return_value=None):
            graph._adapt_image_set_video_pipeline()

        types_by_id = {n.id: n.type for n in graph.nodes}
        # parsebin and avdec_h264 are no-ops for raw video and must
        # become identity to keep the topology intact.
        self.assertEqual(types_by_id["2"], "identity")
        self.assertEqual(types_by_id["7"], "identity")
        # The image decoder itself must be preserved.
        self.assertEqual(types_by_id["1"], "jpegdec")
        # The CPU adaptation also injects a ``videoconvert ! video/x-raw,
        # format=I420`` pair right after the image decoder (step 0), so
        # the node count grows by exactly 2 compared with the original
        # graph (11 + 2 == 13).
        self.assertEqual(len(graph.nodes), 13)
        self.assertEqual(sum(1 for n in graph.nodes if n.type == "videoconvert"), 1)
        self.assertEqual(
            sum(
                1
                for n in graph.nodes
                if n.type == "video/x-raw" and n.data.get("format") == "I420"
            ),
            1,
        )

    def test_encoder_chain_inserted_before_splitmuxsink(self) -> None:
        graph = self._smart_nvr_like_graph()

        with patch(
            "video_encoder.VideoEncoder._select_element",
            return_value="openh264enc bitrate=16000000 complexity=low",
        ):
            graph._adapt_image_set_video_pipeline()

        types_in_order = [n.type for n in graph.nodes]
        # The injected chain must end with h264parse right before the
        # container sink and contain a videoconvert + an h264 encoder.
        self.assertIn("videoconvert", types_in_order)
        self.assertIn("h264parse", types_in_order)
        self.assertTrue(
            any("openh264enc" in t for t in types_in_order),
            f"expected an openh264enc element in {types_in_order}",
        )

        # Connectivity check: queue(4) -> videoconvert -> encoder ->
        # h264parse -> splitmuxsink(5). The CPU adaptation also injects
        # a separate ``videoconvert ! I420`` pair right after the
        # image decoder (step 0), so there are now TWO ``videoconvert``
        # nodes in the graph; we have to pick the one that actually
        # links to the encoder.
        edges = [(e.source, e.target) for e in graph.edges]
        encoder_id = next(n.id for n in graph.nodes if "openh264enc" in n.type)
        h264parse_id = next(n.id for n in graph.nodes if n.type == "h264parse")
        # ``videoconvert`` directly upstream of the encoder.
        videoconvert_id = next(src for src, tgt in edges if tgt == encoder_id)
        self.assertEqual(
            next(n.type for n in graph.nodes if n.id == videoconvert_id),
            "videoconvert",
        )

        self.assertIn(("4", videoconvert_id), edges)
        self.assertIn((videoconvert_id, encoder_id), edges)
        self.assertIn((encoder_id, h264parse_id), edges)
        self.assertIn((h264parse_id, "5"), edges)
        # The original direct queue->splitmuxsink edge must be gone.
        self.assertNotIn(("4", "5"), edges)

    def test_no_op_when_no_image_set_source(self) -> None:
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "v.mp4"}),
                Node(id="1", type="parsebin", data={}),
                Node(id="2", type="avdec_h264", data={}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="e0", source="0", target="1"),
                Edge(id="e1", source="1", target="2"),
                Edge(id="e2", source="2", target="3"),
            ],
        )

        graph._adapt_image_set_video_pipeline()

        types_in_order = [n.type for n in graph.nodes]
        # Without an image-set source the adapter must leave the
        # video-centric pipeline untouched.
        self.assertEqual(
            types_in_order, ["filesrc", "parsebin", "avdec_h264", "fakesink"]
        )

    def test_vamemory_capsfilter_degraded_to_plain_video_x_raw(self) -> None:
        """
        Smart NVR GPU template ships with
        ``video/x-raw(memory:VAMemory)`` capsfilters paired with VA
        video decoders (``vah264dec``). After image-set adaptation
        the VA decoder becomes ``identity`` (which cannot negotiate
        VAMemory) and the upstream chain produces system memory.
        The leftover VAMemory capsfilters must therefore be degraded
        to plain ``video/x-raw`` capsfilters; otherwise the pipeline
        fails at parse time with ``can't handle caps
        video/x-raw(memory:VAMemory)``.
        """
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesrc",
                    data={"__image_set": "jpg", "location": "x"},
                ),
                Node(id="1", type="jpegdec", data={}),
                Node(id="2", type="vah264dec", data={}),
                Node(
                    id="3",
                    type="video/x-raw(memory:VAMemory)",
                    data={"__node_kind": "caps"},
                ),
                Node(id="4", type="gvafpscounter", data={}),
                Node(
                    id="5",
                    type="video/x-raw(memory:VAMemory)",
                    data={"__node_kind": "caps", "width": "320", "height": "240"},
                ),
                Node(id="6", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="e0", source="0", target="1"),
                Edge(id="e1", source="1", target="2"),
                Edge(id="e2", source="2", target="3"),
                Edge(id="e3", source="3", target="4"),
                Edge(id="e4", source="4", target="5"),
                Edge(id="e5", source="5", target="6"),
            ],
        )

        with patch("video_encoder.VideoEncoder._select_element", return_value=None):
            graph._adapt_image_set_video_pipeline()

        types_by_id = {n.id: n.type for n in graph.nodes}
        # vah264dec replaced with identity (Step 1).
        self.assertEqual(types_by_id["2"], "identity")
        # Both VAMemory capsfilters degraded to plain video/x-raw
        # (Step 1b). Their data fields (width/height markers) are
        # preserved because only the type prefix is rewritten.
        self.assertEqual(types_by_id["3"], "video/x-raw")
        self.assertEqual(types_by_id["5"], "video/x-raw")
        caps5 = next(n for n in graph.nodes if n.id == "5")
        self.assertEqual(caps5.data.get("width"), "320")
        self.assertEqual(caps5.data.get("height"), "240")

    def test_vamemory_capsfilter_without_kind_marker_is_also_degraded(
        self,
    ) -> None:
        """
        Regression test for Simple NVR GPU + image-set: the YAML
        parser only marks a caps node with ``__node_kind=caps`` when
        the segment carries at least one ``key=value`` pair. A bare
        ``video/x-raw(memory:VAMemory)`` segment is therefore loaded
        as a node with empty ``data`` (no kind marker). Step 1b must
        still degrade that node, otherwise the leftover VAMemory caps
        breaks the pipeline at parse time with
        ``identity can't handle caps video/x-raw(memory:VAMemory)``.
        """
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesrc",
                    data={"__image_set": "jpg", "location": "x"},
                ),
                Node(id="1", type="jpegdec", data={}),
                Node(id="2", type="vah264dec", data={}),
                # NOTE: no ``__node_kind`` marker - this mirrors how
                # ``Graph.from_pipeline_description`` parses a bare
                # ``video/x-raw(memory:VAMemory)`` segment.
                Node(id="3", type="video/x-raw(memory:VAMemory)", data={}),
                Node(id="4", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="e0", source="0", target="1"),
                Edge(id="e1", source="1", target="2"),
                Edge(id="e2", source="2", target="3"),
                Edge(id="e3", source="3", target="4"),
            ],
        )

        with patch("video_encoder.VideoEncoder._select_element", return_value=None):
            graph._adapt_image_set_video_pipeline()

        types_by_id = {n.id: n.type for n in graph.nodes}
        # vah264dec replaced with identity (Step 1).
        self.assertEqual(types_by_id["2"], "identity")
        # Bare VAMemory capsfilter degraded to plain video/x-raw
        # (Step 1b heuristic on type prefix).
        self.assertEqual(types_by_id["3"], "video/x-raw")

    def test_vamemory_capsfilter_preserved_on_gpu_target(self) -> None:
        """
        Regression for Smart NVR GPU + image-set:
        ``_adapt_image_set_video_pipeline(target_device='GPU')`` must
        NOT degrade ``video/x-raw(memory:VAMemory)`` capsfilters. On
        GPU/NPU, ``_upgrade_image_set_for_va_memory`` later inserts
        ``vapostproc ! video/x-raw(memory:VAMemory),format=NV12``
        right after the image decoder, so a leftover VAMemory caps
        node further downstream (here mimicking the post-tee branch
        of Smart NVR: ``identity ! video/x-raw(memory:VAMemory) !
        gvafpscounter``) is fed VA frames and must stay intact.
        Degrading it would yield ``identity can't handle caps
        video/x-raw`` at parse time, which is exactly the failure
        observed in the field.
        """
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesrc",
                    data={"__image_set": "jpg", "location": "x"},
                ),
                Node(id="1", type="jpegdec", data={}),
                Node(id="2", type="vah264dec", data={}),
                Node(
                    id="3",
                    type="video/x-raw(memory:VAMemory)",
                    data={"__node_kind": "caps"},
                ),
                Node(id="4", type="gvafpscounter", data={}),
                Node(id="5", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="e0", source="0", target="1"),
                Edge(id="e1", source="1", target="2"),
                Edge(id="e2", source="2", target="3"),
                Edge(id="e3", source="3", target="4"),
                Edge(id="e4", source="4", target="5"),
            ],
        )

        with patch("video_encoder.VideoEncoder._select_element", return_value=None):
            graph._adapt_image_set_video_pipeline(target_device="GPU")

        types_by_id = {n.id: n.type for n in graph.nodes}
        # vah264dec is still replaced with identity (Step 1).
        self.assertEqual(types_by_id["2"], "identity")
        # Step 1b is a no-op on GPU: the VAMemory capsfilter survives
        # untouched so that the VA frames produced upstream (by the
        # vapostproc bridge inserted later) can pass through.
        self.assertEqual(types_by_id["3"], "video/x-raw(memory:VAMemory)")

    def test_vamemory_capsfilter_left_alone_for_non_image_set_pipeline(
        self,
    ) -> None:
        """
        The VAMemory capsfilter degrade must only run for image-set
        pipelines; regular video pipelines (filesrc + parsebin +
        vah264dec) must keep their VAMemory capsfilters intact.
        """
        graph = Graph(
            nodes=[
                Node(id="0", type="filesrc", data={"location": "v.mp4"}),
                Node(id="1", type="parsebin", data={}),
                Node(id="2", type="vah264dec", data={}),
                Node(
                    id="3",
                    type="video/x-raw(memory:VAMemory)",
                    data={"__node_kind": "caps"},
                ),
                Node(id="4", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="e0", source="0", target="1"),
                Edge(id="e1", source="1", target="2"),
                Edge(id="e2", source="2", target="3"),
                Edge(id="e3", source="3", target="4"),
            ],
        )

        graph._adapt_image_set_video_pipeline()

        types_by_id = {n.id: n.type for n in graph.nodes}
        # No image-set source -> no rewriting at all.
        self.assertEqual(types_by_id["2"], "vah264dec")
        self.assertEqual(types_by_id["3"], "video/x-raw(memory:VAMemory)")

    def test_nv12_caps_injected_before_gvamotiondetect(self) -> None:
        """
        ``gvamotiondetect`` only accepts NV12 raw video. Image
        decoders such as ``jpegdec`` produce I420 by default, so the
        link fails at parse time. The adapter must inject
        ``videoconvert ! video/x-raw,format=NV12`` between the image
        decoder and the motion-detect element.
        """
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesrc",
                    data={"__image_set": "jpg", "location": "x"},
                ),
                Node(id="1", type="jpegdec", data={}),
                Node(id="2", type="gvamotiondetect", data={}),
                Node(id="3", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="e0", source="0", target="1"),
                Edge(id="e1", source="1", target="2"),
                Edge(id="e2", source="2", target="3"),
            ],
        )

        with patch("video_encoder.VideoEncoder._select_element", return_value=None):
            graph._adapt_image_set_video_pipeline()

        # Two ``videoconvert`` elements must end up in the graph:
        #   - one inserted by step 0 right after the image decoder
        #     (followed by an I420 capsfilter);
        #   - one inserted by step 3 right in front of gvamotiondetect
        #     (followed by an NV12 capsfilter).
        videoconvert_nodes = [n for n in graph.nodes if n.type == "videoconvert"]
        self.assertEqual(len(videoconvert_nodes), 2)
        nv12_caps_nodes = [
            n
            for n in graph.nodes
            if n.type == "video/x-raw"
            and str(n.data.get("format", "")).upper() == "NV12"
        ]
        self.assertEqual(len(nv12_caps_nodes), 1)
        i420_caps_nodes = [
            n
            for n in graph.nodes
            if n.type == "video/x-raw"
            and str(n.data.get("format", "")).upper() == "I420"
        ]
        self.assertEqual(len(i420_caps_nodes), 1)

        edges = [(e.source, e.target) for e in graph.edges]
        # Identify the videoconvert that feeds the NV12 capsfilter -
        # that is the step 3 one, sitting in front of gvamotiondetect.
        nv12_caps_id = nv12_caps_nodes[0].id
        nv12_videoconvert_id = next(src for src, tgt in edges if tgt == nv12_caps_id)
        self.assertEqual(
            next(n.type for n in graph.nodes if n.id == nv12_videoconvert_id),
            "videoconvert",
        )
        # jpegdec(1) -> [step 0 videoconvert] -> [I420 caps] ->
        #   [step 3 videoconvert] -> [NV12 caps] -> gvamotiondetect(2)
        self.assertIn((nv12_videoconvert_id, nv12_caps_id), edges)
        self.assertIn((nv12_caps_id, "2"), edges)

    def test_nv12_caps_not_reinjected_when_already_present(self) -> None:
        """
        If the user/template already supplies NV12 caps upstream of
        ``gvamotiondetect``, the adapter must not insert a redundant
        videoconvert/caps pair.
        """
        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesrc",
                    data={"__image_set": "jpg", "location": "x"},
                ),
                Node(id="1", type="jpegdec", data={}),
                Node(id="2", type="videoconvert", data={}),
                Node(id="3", type="video/x-raw", data={"format": "NV12"}),
                Node(id="4", type="gvamotiondetect", data={}),
                Node(id="5", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="e0", source="0", target="1"),
                Edge(id="e1", source="1", target="2"),
                Edge(id="e2", source="2", target="3"),
                Edge(id="e3", source="3", target="4"),
                Edge(id="e4", source="4", target="5"),
            ],
        )

        with patch("video_encoder.VideoEncoder._select_element", return_value=None):
            graph._adapt_image_set_video_pipeline()

        # Exactly one videoconvert and one NV12 caps node - the
        # originals; no extras injected.
        self.assertEqual(len([n for n in graph.nodes if n.type == "videoconvert"]), 1)
        self.assertEqual(
            len(
                [
                    n
                    for n in graph.nodes
                    if n.type == "video/x-raw"
                    and str(n.data.get("format", "")).upper() == "NV12"
                ]
            ),
            1,
        )


class TestInternalMarkersStrippedFromPipelineDescription(unittest.TestCase):
    """
    Keys in ``Node.data`` whose name starts with ``__`` are reserved for
    internal use by the graph layer (e.g. ``__node_kind`` for caps
    discrimination, ``__image_set`` for image-set source round-tripping).
    They must be filtered out when serializing the graph to a GStreamer
    pipeline description string - otherwise the GStreamer parser rejects
    the pipeline with ``no property "__xxx" in element "yyy"``.
    """

    @patch("graph.SupportedModelsManager")
    @patch("graph.VideosManager")
    def test_image_set_marker_not_emitted_on_multifilesrc(
        self, mock_videos_cls, mock_models_cls
    ) -> None:
        mock_videos_cls.return_value = mock_videos_manager_instance
        mock_models_cls.return_value = mock_models_manager_instance

        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="multifilesrc",
                    data={
                        "location": "/images/input/uploaded/x/x_%02d.jpg",
                        "index": "1",
                        "stop-index": "40",
                        "loop": "false",
                        "caps": "image/jpeg,framerate=30/1",
                        "__image_set": "jpg",
                    },
                ),
                Node(id="1", type="jpegdec", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

        description = graph.to_pipeline_description()

        self.assertNotIn("__image_set", description)
        # Real properties must remain.
        self.assertIn("location=/images/input/uploaded/x/x_%02d.jpg", description)
        self.assertIn("stop-index=40", description)
        self.assertIn("loop=false", description)

    @patch("graph.SupportedModelsManager")
    @patch("graph.VideosManager")
    def test_arbitrary_double_underscore_keys_are_stripped(
        self, mock_videos_cls, mock_models_cls
    ) -> None:
        mock_videos_cls.return_value = mock_videos_manager_instance
        mock_models_cls.return_value = mock_models_manager_instance

        graph = Graph(
            nodes=[
                Node(
                    id="0",
                    type="videotestsrc",
                    data={"num-buffers": "10", "__internal_marker": "should-not-leak"},
                ),
                Node(id="1", type="fakesink", data={}),
            ],
            edges=[Edge(id="0", source="0", target="1")],
        )

        description = graph.to_pipeline_description()

        self.assertNotIn("__internal_marker", description)
        self.assertNotIn("should-not-leak", description)
        self.assertIn("num-buffers=10", description)


class TestWhitespaceValuesQuoted(unittest.TestCase):
    """Property values with whitespace must be quoted in launch strings."""

    @staticmethod
    def _description(location: str) -> str:
        graph = Graph(
            nodes=[
                Node(id="0", type="identity", data={"location": location}),
                Node(id="1", type="fakesink", data={}),
            ],
            edges=[Edge(id="0", source="0", target="1")],
        )
        return graph.to_pipeline_description()

    def test_value_with_spaces_and_parentheses_is_quoted(self) -> None:
        path = "/models/output/geti/yolox-tiny (09e2b40d)/fp16/model.xml"
        self.assertIn(f'location="{path}"', self._description(path))

    def test_value_without_whitespace_is_unchanged(self) -> None:
        self.assertIn("location=/tmp/foo.mp4", self._description("/tmp/foo.mp4"))

    def test_literal_surrounding_quotes_are_preserved(self) -> None:
        location = '"/tmp/a b.mp4"'
        description = self._description(location)
        self.assertIn(r'location="\"/tmp/a b.mp4\""', description)
        imported = Graph.from_pipeline_description(description)
        self.assertEqual(imported.nodes[0].data["location"], location)


class TestGigECameraSource(unittest.TestCase):
    """GigE Vision cameras: ``gige://<camera-name>`` sources mapped to ``aravissrc``."""

    @staticmethod
    def _advanced_graph() -> Graph:
        return Graph(
            nodes=[
                Node(id="0", type="v4l2src", data={"device": "/dev/video0"}),
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

    @staticmethod
    def _aravissrc_graph() -> Graph:
        return Graph(
            nodes=[
                Node(id="0", type="aravissrc", data={"camera-name": "192.168.1.50"}),
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

    def _apply_source(self, source: str) -> Graph:
        advanced = self._advanced_graph()
        simple = advanced.to_simple_view()
        modified = Graph.from_dict(simple.to_dict())
        for node in modified.nodes:
            if node.type == "source":
                node.data["source"] = source
        return Graph.apply_simple_view_changes(
            modified_simple=modified,
            original_simple=simple,
            original_advanced=advanced,
        )

    def test_gige_source_maps_to_aravissrc(self):
        for camera_name in ("192.168.1.50", "Basler-acA1920-25gc-12345678"):
            with self.subTest(camera_name=camera_name):
                result = self._apply_source(f"gige://{camera_name}")

                self.assertEqual(result.nodes[0].type, "aravissrc")
                self.assertEqual(result.nodes[0].data, {"camera-name": camera_name})
                self.assertIn(
                    f"aravissrc camera-name={camera_name} ! decodebin3",
                    result.to_pipeline_description(),
                )

    def test_gige_source_without_camera_name_raises_error(self):
        with self.assertRaises(ValueError) as cm:
            self._apply_source("gige://")
        self.assertIn("IP address or Aravis device ID", str(cm.exception))

    def test_aravissrc_converted_to_generic_camera_source(self):
        simple = self._aravissrc_graph().to_simple_view()

        self.assertEqual(simple.nodes[0].type, "source")
        self.assertEqual(
            simple.nodes[0].data,
            {"kind": InputKind.CAMERA, "source": "gige://192.168.1.50"},
        )

    @patch("graph.VideosManager")
    def test_looping_not_supported_for_aravissrc(self, _mock_videos_cls):
        with self.assertRaises(ValueError) as cm:
            self._aravissrc_graph().apply_looping_modifications()
        self.assertIn("aravissrc", str(cm.exception))

    @patch("managers.camera_manager.CameraManager")
    def test_determine_input_codec_returns_pixel_format(self, mock_manager_cls):
        details = MagicMock()
        details.current_capture.pixel_format = "BayerRG8"
        mock_manager_cls.return_value.get_gige_camera_details_by_ip.return_value = (
            details
        )

        codec = self._aravissrc_graph().determine_input_codec()

        self.assertEqual(codec, "BayerRG8")
        mock_manager_cls.return_value.get_gige_camera_details_by_ip.assert_called_once_with(
            "192.168.1.50"
        )

    @patch("managers.camera_manager.CameraManager")
    def test_determine_input_codec_unknown_camera_returns_none(self, mock_manager_cls):
        mock_manager_cls.return_value.get_gige_camera_details_by_ip.return_value = None

        self.assertIsNone(self._aravissrc_graph().determine_input_codec())

    def test_bayer_format_replaces_decodebin3_with_bayer2rgb(self):
        result = self._aravissrc_graph().apply_decodebin3_replacement(
            codec="BayerRG8", target_device="CPU"
        )

        self.assertEqual(
            [n.type for n in result.nodes],
            ["aravissrc", "bayer2rgb", "videoconvert", "fakesink"],
        )
        self.assertIn(
            "aravissrc camera-name=192.168.1.50 ! bayer2rgb ! videoconvert ! fakesink",
            result.to_pipeline_description(),
        )

    def test_mono_format_replaces_decodebin3_with_videoconvert(self):
        result = self._aravissrc_graph().apply_decodebin3_replacement(
            codec="Mono8", target_device="CPU"
        )

        self.assertEqual(
            [n.type for n in result.nodes],
            ["aravissrc", "videoconvert", "fakesink"],
        )


class TestCustomRtspSource(unittest.TestCase):
    """Custom (user-provided) RTSP URLs used as camera sources."""

    URL = "rtsp://mediamtx:8554/custom"

    @staticmethod
    def _advanced_graph(location: str = "rtsp://mediamtx:8554/custom") -> Graph:
        return Graph(
            nodes=[
                Node(id="0", type="rtspsrc", data={"location": location}),
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )

    def _apply_source(self, source: str) -> Graph:
        advanced = Graph(
            nodes=[
                Node(id="0", type="v4l2src", data={"device": "/dev/video0"}),
                Node(id="1", type="decodebin3", data={}),
                Node(id="2", type="fakesink", data={}),
            ],
            edges=[
                Edge(id="0", source="0", target="1"),
                Edge(id="1", source="1", target="2"),
            ],
        )
        simple = advanced.to_simple_view()
        modified = Graph.from_dict(simple.to_dict())
        for node in modified.nodes:
            if node.type == "source":
                node.data["source"] = source
        return Graph.apply_simple_view_changes(
            modified_simple=modified,
            original_simple=simple,
            original_advanced=advanced,
        )

    def test_custom_rtsp_url_maps_to_rtspsrc(self):
        result = self._apply_source(f"  {self.URL} ")

        self.assertEqual(result.nodes[0].type, "rtspsrc")
        self.assertEqual(result.nodes[0].data, {"location": self.URL})
        self.assertIn(
            f"rtspsrc location={self.URL} ! decodebin3",
            result.to_pipeline_description(),
        )

    def test_invalid_rtsp_url_in_simple_view_raises_error(self):
        for source in [
            "rtsp://host/stream ! filesink location=/tmp/x",
            'rtsp://host/"stream"',
            "rtsp://user:pass@host/stream",
            "rtsp:///stream",
        ]:
            with self.subTest(source=source):
                with self.assertRaises(ValueError) as cm:
                    self._apply_source(source)
                self.assertIn("Invalid RTSP source", str(cm.exception))

    def test_validate_rtsp_sources_accepts_valid_url(self):
        self._advanced_graph().validate_rtsp_sources()

    def test_validate_rtsp_sources_rejects_invalid_url(self):
        for location in ["rtsp://host/a,b", "http://host/stream", ""]:
            with self.subTest(location=location):
                with self.assertRaises(ValueError) as cm:
                    self._advanced_graph(location).validate_rtsp_sources()
                self.assertIn("rtspsrc element '0'", str(cm.exception))

    @patch("graph.probe_rtsp_codec", return_value="h264")
    @patch("managers.camera_manager.CameraManager")
    def test_determine_input_codec_probes_unknown_stream(
        self, mock_manager_cls, mock_probe
    ):
        manager = mock_manager_cls.return_value
        manager.get_network_camera_details_by_rtsp_url.return_value = None
        manager.get_encoding_for_rtsp_url.return_value = None

        self.assertEqual(self._advanced_graph().determine_input_codec(), "h264")
        mock_probe.assert_called_once_with(self.URL)

    @patch("graph.probe_rtsp_codec", return_value=None)
    @patch("managers.camera_manager.CameraManager")
    def test_determine_input_codec_probe_failure_returns_none(
        self, mock_manager_cls, mock_probe
    ):
        manager = mock_manager_cls.return_value
        manager.get_network_camera_details_by_rtsp_url.return_value = None
        manager.get_encoding_for_rtsp_url.return_value = None

        self.assertIsNone(self._advanced_graph().determine_input_codec())
        mock_probe.assert_called_once()

    @patch("graph.probe_rtsp_codec")
    @patch("managers.camera_manager.CameraManager")
    def test_determine_input_codec_prefers_onvif_profile(
        self, mock_manager_cls, mock_probe
    ):
        details = MagicMock()
        details.best_profile.encoding = "H265"
        mock_manager_cls.return_value.get_network_camera_details_by_rtsp_url.return_value = details

        self.assertEqual(self._advanced_graph().determine_input_codec(), "H265")
        mock_probe.assert_not_called()


if __name__ == "__main__":
    unittest.main()
