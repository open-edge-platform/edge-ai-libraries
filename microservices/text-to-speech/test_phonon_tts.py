# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Phonon engine: voice handling, streaming and model fetch, with a fake ptts
module so no model is loaded and nothing is downloaded."""

import json
import os
import sys
import tempfile
import unittest
from types import ModuleType
from unittest.mock import patch

import numpy as np

from components.tts.base import TTSServiceConfig
from components.tts.factory import create_tts_service
from utils import ensure_phonon


class _FakeStream:
    def __init__(self, chunks):
        self._chunks = chunks

    def __enter__(self):
        return iter(self._chunks)

    def __exit__(self, *exc):
        return False


class _FakeTTS:
    sample_rate = 24000
    quant = "q8"

    def __init__(self, model_dir, **kwargs):
        self.model_dir = model_dir
        self.kwargs = kwargs
        self.calls = []

    def synth(self, text, voice, seed):
        self.calls.append(("synth", text, voice, seed))
        return np.zeros(2400, dtype=np.float32)

    def stream(self, text, voice, seed):
        self.calls.append(("stream", text, voice, seed))
        return _FakeStream([np.full(1920, 0.1, dtype=np.float32), np.full(480, 0.2, dtype=np.float32)])


def _fake_ptts(order):
    module = ModuleType("ptts")

    def set_num_threads(n):
        order.append(("threads", n))

    def tts(model_dir, **kwargs):
        order.append(("load", model_dir))
        return _FakeTTS(model_dir, **kwargs)

    module.set_num_threads = set_num_threads
    module.TTS = tts
    return module


def _config(speaker="Zoey"):
    return dict(
        session_id="test", model_name="phonon", runtime="phonon", device="CPU", dtype="fp32",
        model_variant="default", default_speaker=speaker, default_language="English",
    )


class PhononTTSTests(unittest.TestCase):
    def setUp(self):
        from components.tts.phonon.phonon_tts import PhononTTSService

        PhononTTSService._models.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.voices = os.path.join(self.tmp.name, "phonon-voices")
        os.makedirs(os.path.join(self.voices, "voices"))
        entries = [
            {"filename": "voices/zoey.safetensors", "name": "Zoey"},
            {"filename": "voices/juniper.safetensors", "name": "Juniper"},
        ]
        with open(os.path.join(self.voices, "voices.jsonl"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(json.dumps(e) for e in entries) + "\n")
        open(os.path.join(self.voices, "voices/zoey.safetensors"), "wb").close()   # Juniper is not on disk
        self.order = []
        self.patches = [
            patch.dict(sys.modules, {"ptts": _fake_ptts(self.order)}),
            patch("components.tts.phonon.phonon_tts.ensure_phonon",
                  return_value=(os.path.join(self.tmp.name, "model"), self.voices)),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def test_factory_selects_phonon_and_sets_threads_before_load(self):
        service = create_tts_service(**_config())
        self.assertEqual(type(service).__name__, "PhononTTSService")
        self.assertEqual([step for step, _ in self.order], ["threads", "load"])
        self.assertEqual(service.t.kwargs["voice_catalog"], self.voices)
        self.assertEqual(service.t.kwargs["quant"], "q8")

    def test_synthesize_returns_float32_at_24k(self):
        service = create_tts_service(**_config())
        result = service.synthesize("One coffee, please.")
        self.assertEqual(result["sampling_rate"], 24000)
        self.assertEqual(result["audio"].dtype, np.float32)
        self.assertEqual(result["speaker"], "Zoey")
        self.assertAlmostEqual(result["duration"], 0.1)

    def test_voice_not_on_disk_falls_back_to_default(self):
        service = create_tts_service(**_config())
        for asked in ("af_heart", "Juniper"):          # another model's voice; a catalog voice not fetched
            result = service.synthesize("Hello.", speaker=asked)
            self.assertEqual(result["speaker"], "Zoey")
        self.assertEqual({call[2] for call in service.t.calls}, {"Zoey"})

    def test_stream_yields_decoder_chunks(self):
        service = create_tts_service(**_config())
        chunks = list(service.synthesize_stream("A burger and fries."))
        self.assertEqual([len(c["audio"]) for c in chunks], [1920, 480])
        self.assertEqual(service.t.calls[0][0], "stream")

    def test_instructions_rejected(self):
        service = create_tts_service(**_config())
        with self.assertRaises(ValueError):
            service.synthesize("Hello.", instructions="whisper")


class EnsurePhononTests(unittest.TestCase):
    def test_present_files_are_not_downloaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir, vdir = os.path.join(tmp, "phonon", "phonon-31m-en"), os.path.join(tmp, "phonon", "phonon-voices")
            os.makedirs(mdir)
            os.makedirs(os.path.join(vdir, "voices"))
            for name in ensure_phonon.MODEL_FILES:
                open(os.path.join(mdir, name), "wb").close()
            with open(os.path.join(vdir, "voices.jsonl"), "w", encoding="utf-8") as handle:
                handle.write(json.dumps({"filename": "voices/z.safetensors", "name": "Zoey"}) + "\n")
            open(os.path.join(vdir, "voices/z.safetensors"), "wb").close()
            with patch.object(ensure_phonon, "base_dir", return_value=os.path.join(tmp, "phonon")), \
                    patch("huggingface_hub.hf_hub_download") as download:
                self.assertEqual(ensure_phonon.ensure_phonon("zoey"), (mdir, vdir))
                download.assert_not_called()

    def test_unknown_voice_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            vdir = os.path.join(tmp, "phonon", "phonon-voices")
            os.makedirs(vdir)
            with open(os.path.join(vdir, "voices.jsonl"), "w", encoding="utf-8") as handle:
                handle.write(json.dumps({"filename": "voices/z.safetensors", "name": "Zoey"}) + "\n")
            with patch.object(ensure_phonon, "base_dir", return_value=os.path.join(tmp, "phonon")), \
                    patch.object(ensure_phonon, "_fetch"):
                with self.assertRaises(ValueError):
                    ensure_phonon.ensure_phonon("NotAVoice")


if __name__ == "__main__":
    unittest.main()
