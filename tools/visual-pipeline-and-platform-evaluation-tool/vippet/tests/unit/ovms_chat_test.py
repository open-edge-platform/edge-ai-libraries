# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ovms_chat


def _make_llm(root: Path, rel_path: str) -> None:
    model_dir = root / rel_path
    model_dir.mkdir(parents=True)
    for name in (
        "openvino_model.xml",
        "openvino_tokenizer.xml",
        "openvino_detokenizer.xml",
        "generation_config.json",
    ):
        (model_dir / name).write_text("x", encoding="utf-8")


class OvmsChatTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        root = Path(self.temp_dir.name)
        self.models = root / "models"
        self.config_dir = root / "ovms-config"
        self.models.mkdir()
        for name, value in (
            ("MODELS_PATH", str(self.models)),
            ("OVMS_MODELS_PATH", "/models/output"),
            ("OVMS_CONFIG_DIR", str(self.config_dir)),
            ("OVMS_CONFIG_FILE", str(self.config_dir / "config.json")),
        ):
            patcher = patch.object(ovms_chat, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_lists_model_download_and_huggingface_llms(self) -> None:
        _make_llm(self.models, "openvino_models/gpu/int4/Qwen/Qwen3-0.6B")
        _make_llm(self.models, "openvino_models/cpu/int4/Qwen/Qwen3-0.6B")
        _make_llm(self.models, "huggingface/OpenVINO_Phi-4-mini-instruct-int4-ov")
        whisper = self.models / "huggingface/OpenVINO_whisper-base"
        whisper.mkdir(parents=True)
        (whisper / "openvino_encoder_model.xml").write_text("x", encoding="utf-8")

        models = ovms_chat.list_chat_models()

        self.assertEqual(
            [(m.name, m.precision, m.source) for m in models],
            [
                ("OpenVINO_Phi-4-mini-instruct-int4-ov", "INT4", "huggingface"),
                ("Qwen/Qwen3-0.6B", "INT4", "model-download"),
            ],
        )
        self.assertEqual(models[1].id, "openvino_models/cpu/int4/Qwen/Qwen3-0.6B")

    def test_configure_servable_writes_graph_and_config(self) -> None:
        model_id = "openvino_models/gpu/int4/Qwen/Qwen3-0.6B"
        _make_llm(self.models, model_id)

        name = ovms_chat.configure_servable(model_id, "GPU")

        self.assertTrue(name.endswith("-gpu"))
        graph = (self.config_dir / name / "graph.pbtxt").read_text(encoding="utf-8")
        self.assertIn(f'models_path: "/models/output/{model_id}"', graph)
        self.assertIn('device: "GPU"', graph)
        config = json.loads((self.config_dir / "config.json").read_text())
        self.assertEqual(
            [entry["name"] for entry in config["mediapipe_config_list"]], [name]
        )
        self.assertEqual(
            config["mediapipe_config_list"][0]["graph_path"],
            os.path.join(str(self.config_dir), name, "graph.pbtxt"),
        )

        other = ovms_chat.configure_servable(model_id, "CPU")
        config = json.loads((self.config_dir / "config.json").read_text())
        self.assertEqual(
            [entry["name"] for entry in config["mediapipe_config_list"]], [other]
        )

    def test_configure_servable_resolves_npu_export(self) -> None:
        cpu_id = "openvino_models/cpu/int4/Qwen/Qwen3-0.6B"
        npu_id = "openvino_models/npu/int4/Qwen/Qwen3-0.6B-cw"
        _make_llm(self.models, cpu_id)
        _make_llm(self.models, npu_id)

        name = ovms_chat.configure_servable(
            "openvino_models/cpu/int4/Qwen/Qwen3-0.6B", "NPU"
        )

        graph = (self.config_dir / name / "graph.pbtxt").read_text(encoding="utf-8")
        self.assertIn(f'models_path: "/models/output/{npu_id}"', graph)
        self.assertIn('device: "NPU"', graph)

    def test_configure_servable_rejects_unknown_model(self) -> None:
        with self.assertRaises(ovms_chat.ChatModelNotFoundError):
            ovms_chat.configure_servable("../../etc", "CPU")

    def test_ensure_config_creates_empty_config(self) -> None:
        ovms_chat.ensure_ovms_config()

        config = json.loads((self.config_dir / "config.json").read_text())
        self.assertEqual(config["mediapipe_config_list"], [])


if __name__ == "__main__":
    unittest.main()
