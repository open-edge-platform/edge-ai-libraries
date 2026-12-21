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


def _make_encoder(root: Path, rel_path: str, architecture: str) -> None:
    model_dir = root / rel_path
    model_dir.mkdir(parents=True)
    for name in ("openvino_model.xml", "openvino_tokenizer.xml"):
        (model_dir / name).write_text("x", encoding="utf-8")
    (model_dir / "config.json").write_text(
        json.dumps({"architectures": [architecture]}), encoding="utf-8"
    )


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

    def test_lists_retrieval_models_by_architecture(self) -> None:
        _make_llm(self.models, "openvino_models/gpu/int4/Qwen/Qwen3-0.6B")
        _make_encoder(
            self.models, "openvino_models/cpu/fp16/BAAI/bge-small-en-v1.5", "BertModel"
        )
        _make_encoder(
            self.models,
            "openvino_models/cpu/fp16/BAAI/bge-reranker-base",
            "XLMRobertaForSequenceClassification",
        )

        self.assertEqual(
            [m.name for m in ovms_chat.list_retrieval_models("embedding")],
            ["BAAI/bge-small-en-v1.5"],
        )
        self.assertEqual(
            [m.name for m in ovms_chat.list_retrieval_models("reranker")],
            ["BAAI/bge-reranker-base"],
        )
        self.assertEqual(
            [m.name for m in ovms_chat.list_chat_models()], ["Qwen/Qwen3-0.6B"]
        )

    def test_retrieval_and_chat_servables_coexist(self) -> None:
        llm = "openvino_models/gpu/int4/Qwen/Qwen3-0.6B"
        embedding = "openvino_models/cpu/fp16/BAAI/bge-small-en-v1.5"
        reranker = "openvino_models/cpu/fp16/BAAI/bge-reranker-base"
        _make_llm(self.models, llm)
        _make_encoder(self.models, embedding, "BertModel")
        _make_encoder(self.models, reranker, "XLMRobertaForSequenceClassification")

        chat = ovms_chat.configure_servable(llm, "GPU")
        retrieval = ovms_chat.configure_retrieval_servables(embedding, reranker, "CPU")
        chat_cpu = ovms_chat.configure_servable(llm, "CPU")

        self.assertTrue(retrieval[0].startswith("rag-emb-"))
        self.assertTrue(retrieval[1].startswith("rag-rerank-"))
        self.assertEqual(ovms_chat._configured_servables(), [chat_cpu, *retrieval])
        self.assertNotIn(chat, ovms_chat._configured_servables())
        graph = (self.config_dir / retrieval[1] / "graph.pbtxt").read_text()
        self.assertIn("RerankCalculatorOV", graph)
        self.assertIn(f'models_path: "/models/output/{reranker}"', graph)

        only_embedding = ovms_chat.configure_retrieval_servables(embedding, None, "GPU")
        self.assertEqual(ovms_chat._configured_servables(), [chat_cpu, *only_embedding])

        with self.assertRaises(ovms_chat.ChatModelNotFoundError):
            ovms_chat.configure_retrieval_servables(llm, None, "CPU")

    def test_lists_voice_models_and_voices(self) -> None:
        whisper = "openvino_models/cpu/fp16/openai/whisper-base"
        kokoro = "openvino_models/cpu/int8/hexgrad/Kokoro-82M"
        _make_voice_model(self.models, whisper, "whisper", "openvino_encoder_model.xml")
        _make_voice_model(self.models, kokoro, "kokoro", "openvino_model.xml")
        (self.models / kokoro / "voices").mkdir()
        for name in ("af_heart.bin", "am_adam.bin", "bad name.bin", "notes.txt"):
            (self.models / kokoro / "voices" / name).write_text("x")
        # A PyTorch Whisper snapshot has no OpenVINO IR and cannot be served.
        _make_voice_model(self.models, "huggingface/openai_whisper-base", "whisper", "")

        self.assertEqual(
            [m.id for m in ovms_chat.list_voice_models("speech_to_text")], [whisper]
        )
        self.assertEqual(
            [m.name for m in ovms_chat.list_voice_models("text_to_speech")],
            ["hexgrad/Kokoro-82M"],
        )
        self.assertEqual(ovms_chat.list_tts_voices(kokoro), ["af_heart", "am_adam"])
        self.assertEqual(ovms_chat.list_chat_models(), [])

    def test_voice_servables_coexist_with_chat_and_retrieval(self) -> None:
        llm = "openvino_models/gpu/int4/Qwen/Qwen3-0.6B"
        embedding = "openvino_models/cpu/fp16/BAAI/bge-small-en-v1.5"
        whisper = "openvino_models/cpu/fp16/openai/whisper-base"
        kokoro = "openvino_models/cpu/int8/hexgrad/Kokoro-82M"
        _make_llm(self.models, llm)
        _make_encoder(self.models, embedding, "BertModel")
        _make_voice_model(self.models, whisper, "whisper", "openvino_encoder_model.xml")
        _make_voice_model(self.models, kokoro, "kokoro", "openvino_model.xml")

        retrieval = ovms_chat.configure_retrieval_servables(embedding, None, "CPU")
        voice = ovms_chat.configure_voice_servables(whisper, kokoro, "CPU")
        chat = ovms_chat.configure_servable(llm, "GPU")

        self.assertTrue(voice[0].startswith("voice-stt-"))
        self.assertTrue(voice[1].startswith("voice-tts-"))
        self.assertEqual(ovms_chat._configured_servables(), [chat, *retrieval, *voice])
        stt_graph = (self.config_dir / voice[0] / "graph.pbtxt").read_text()
        self.assertIn("S2tCalculator", stt_graph)
        self.assertIn(f'models_path: "/models/output/{whisper}"', stt_graph)
        tts_graph = (self.config_dir / voice[1] / "graph.pbtxt").read_text()
        self.assertIn("T2sCalculator", tts_graph)
        self.assertIn('target_device: "CPU"', tts_graph)

        voice_gpu = ovms_chat.configure_voice_servables(whisper, kokoro, "GPU")
        self.assertEqual(
            ovms_chat._configured_servables(), [chat, *retrieval, *voice_gpu]
        )

        with self.assertRaises(ovms_chat.ChatModelNotFoundError):
            ovms_chat.configure_voice_servables(kokoro, whisper, "CPU")


def _make_voice_model(root: Path, rel_path: str, model_type: str, xml: str) -> None:
    model_dir = root / rel_path
    model_dir.mkdir(parents=True)
    if xml:
        (model_dir / xml).write_text("x", encoding="utf-8")
    (model_dir / "config.json").write_text(
        json.dumps({"model_type": model_type}), encoding="utf-8"
    )


if __name__ == "__main__":
    unittest.main()
