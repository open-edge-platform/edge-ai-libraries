# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for parsing the built-in pipeline YAML files."""

import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from internal_types import InternalPipeline, InternalPipelineSource
from pipelines.loader import PipelineLoader
from predefined_pipelines import parse_predefined_pipelines

_EXPECTED_IDS = [
    ("age-gender-recognition", ["cpu", "gpu", "gpu-wsl", "npu", "gpu-npu"]),
    ("alerting-vlm", ["cpu", "gpu"]),
    ("cv-triggered-vlm", ["cpu-gpu"]),
    ("defect-detection", ["cpu", "gpu", "gpu-wsl", "npu"]),
    ("face-recognition", ["cpu", "gpu", "gpu-wsl", "npu", "gpu-npu"]),
    ("goods-detection-classification", ["cpu", "gpu", "gpu-wsl", "npu", "gpu-npu"]),
    ("goods-detection", ["cpu", "gpu", "gpu-wsl", "npu"]),
    ("human-pose-detection", ["cpu", "gpu", "npu"]),
    ("license-plate-recognition", ["cpu", "gpu", "gpu-wsl", "gpu-npu"]),
    ("media-decode", ["decode"]),
    ("motion-detection", ["cpu", "gpu", "gpu-wsl", "npu"]),
    ("people-detection-and-tracking", ["gpu"]),
    ("segmentation", ["cpu", "gpu"]),
    ("simple-nvr", ["cpu", "gpu"]),
    ("smart-nvr", ["cpu", "gpu", "gpu-wsl", "npu", "gpu-npu", "npu-gpu"]),
    ("smart-parking", ["cpu", "gpu", "gpu-wsl", "npu", "gpu-npu", "npu-gpu"]),
    ("video-captioning-vlm", ["cpu", "gpu"]),
    ("wind-turbine-anomaly-detection", ["cpu"]),
]

_PIPELINE = "filesrc location=/videos/test.mp4 ! decodebin ! fakesink"

_MOCK_CONFIGS = {
    "config_0.yaml": {
        "name": "object-detection",
        "definition": "Object detection pipeline for testing",
        "tags": ["detection", "test"],
        "thumbnail": "",
        "variants": [
            {"name": name, "pipeline_description": _PIPELINE} for name in ("CPU", "GPU")
        ],
    },
    "config_1.yaml": {
        "name": "classification",
        "definition": "Classification pipeline for testing",
        "tags": ["classification", "test"],
        "variants": [
            {"name": name, "pipeline_description": _PIPELINE}
            for name in ("CPU", "GPU", "NPU")
        ],
    },
}

_videos_manager = MagicMock()
_videos_manager.return_value.get_video_filename.return_value = None
_videos_manager_patcher = patch("graph.VideosManager", _videos_manager)


def setUpModule() -> None:
    _videos_manager_patcher.start()


def tearDownModule() -> None:
    _videos_manager_patcher.stop()


def _parse_configs(configs: dict) -> list[InternalPipeline]:
    with patch("predefined_pipelines.PipelineLoader") as loader:
        loader.list.return_value = list(configs)
        loader.config.side_effect = configs.__getitem__
        loader.get_pipelines_directory.return_value = "/mock/pipelines"
        return parse_predefined_pipelines()


class ParseBuiltInPipelinesTest(unittest.TestCase):
    def test_ids_match_previous_loader(self) -> None:
        ids = [
            (pipeline.id, [variant.id for variant in pipeline.variants])
            for pipeline in parse_predefined_pipelines()
        ]

        self.assertEqual(ids, _EXPECTED_IDS)

    def test_unsupported_variants_kept(self) -> None:
        yaml_variants = {}
        for path in PipelineLoader.list():
            config = PipelineLoader.config(path)
            if config.get("type") != "audio":
                yaml_variants[config["name"]] = [
                    variant["name"] for variant in config["variants"]
                ]

        with patch("device.DeviceDiscovery.list_devices", return_value=[]):
            pipelines = parse_predefined_pipelines()

        self.assertEqual(
            {p.name: [v.name for v in p.variants] for p in pipelines}, yaml_variants
        )
        self.assertTrue(all(v.read_only for p in pipelines for v in p.variants))

    def test_audio_yaml_skipped(self) -> None:
        names = [pipeline.name for pipeline in parse_predefined_pipelines()]

        self.assertNotIn("Speech to Text", names)
        self.assertNotIn("Text to Speech", names)


class ParsedPipelineStructureTest(unittest.TestCase):
    def test_pipelines_have_correct_structure(self) -> None:
        pipelines = _parse_configs(_MOCK_CONFIGS)

        self.assertEqual(
            [p.name for p in pipelines], ["object-detection", "classification"]
        )
        for pipeline in pipelines:
            self.assertEqual(pipeline.source, InternalPipelineSource.PREDEFINED)
            self.assertIsNotNone(pipeline.description)
            self.assertIsInstance(pipeline.created_at, datetime)
            self.assertIsInstance(pipeline.modified_at, datetime)
            self.assertEqual(pipeline.created_at.tzinfo, timezone.utc)
            self.assertGreater(len(pipeline.variants), 1)
            for variant in pipeline.variants:
                self.assertEqual(variant.id, variant.name.lower())
                self.assertTrue(variant.read_only)
                self.assertEqual(variant.created_at.tzinfo, timezone.utc)
                self.assertGreater(len(variant.pipeline_graph.nodes), 0)
                self.assertGreater(len(variant.pipeline_graph_simple.nodes), 0)

    def test_audio_unknown_and_empty_definitions_are_skipped(self) -> None:
        pipelines = _parse_configs(
            {
                "config_0.yaml": _MOCK_CONFIGS["config_0.yaml"],
                "config_1.yaml": {"name": "Speech to Text", "type": "audio"},
                "config_2.yaml": {"type": "unknown", "variants": "invalid"},
                "config_3.yaml": None,
            }
        )

        self.assertEqual([p.name for p in pipelines], ["object-detection"])

    def test_later_file_with_colliding_pipeline_slug_is_skipped(self) -> None:
        duplicate = {
            **_MOCK_CONFIGS["config_1.yaml"],
            "name": "Object Detection",
        }

        with self.assertLogs("predefined_pipelines", level="ERROR") as logs:
            pipelines = _parse_configs(
                {
                    "config_0.yaml": _MOCK_CONFIGS["config_0.yaml"],
                    "config_1.yaml": duplicate,
                }
            )

        self.assertEqual([p.id for p in pipelines], ["object-detection"])
        self.assertEqual(pipelines[0].name, "object-detection")
        self.assertIn("config_0.yaml", logs.output[0])
        self.assertIn("config_1.yaml", logs.output[0])

    def test_later_variant_with_duplicate_id_is_skipped(self) -> None:
        config = {
            **_MOCK_CONFIGS["config_0.yaml"],
            "variants": [
                {"name": name, "pipeline_description": _PIPELINE}
                for name in ("CPU", "cpu", "GPU")
            ],
        }

        with self.assertLogs("predefined_pipelines", level="ERROR"):
            (pipeline,) = _parse_configs({"config_0.yaml": config})

        self.assertEqual(
            [(v.id, v.name) for v in pipeline.variants],
            [("cpu", "CPU"), ("gpu", "GPU")],
        )


if __name__ == "__main__":
    unittest.main()
