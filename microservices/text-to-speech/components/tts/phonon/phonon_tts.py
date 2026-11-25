"""Phonon 31M TTS via ptts (Rust, CPU).

ptts is MIT or Apache-2.0 and the Phonon model and voices are Apache-2.0. It
needs no espeak-ng phonemizer. Output is 24 kHz mono. Like Kokoro it runs on
the CPU outside OpenVINO/PyTorch, so it is offered under every runtime list
and selected by model name (``phonon``).

``synthesize_stream`` yields the decoder's own chunks (about 80 ms of audio
each) instead of one chunk per phrase, so the first audio is ready after the
first decoder step rather than after the first phrase.
"""
import logging
import os
import threading

import numpy as np

from components.tts.base import BaseTTSService, TTSServiceConfig, model_name_matches
from components.tts.text_normalizer import normalize_for_speech
from utils.ensure_phonon import ensure_phonon, local_voices

logger = logging.getLogger(__name__)

IMPLEMENTATION_NAME = "phonon"

_DEFAULT_VOICE = "Zoey"
_QUANT = "q8"
# A fixed seed makes the same text sound the same on every call.
_SEED = 4242
# Cap ptts threads so Phonon does not fight the rest of the pipeline for CPU
# cores. ptts sizes one global pool per process, built on first use, so this
# is applied before the first model load.
_THREADS = int(os.environ.get("TEXT_TO_SPEECH_PHONON_THREADS", "4"))


def matches_model_name(model_name: str) -> bool:
    return model_name_matches(model_name, "phonon")


class PhononTTSService(BaseTTSService):
    _models: dict = {}
    _lock = threading.Lock()

    def __init__(self, config: TTSServiceConfig):
        super().__init__(config)
        model_key = self._get_model_key(IMPLEMENTATION_NAME)
        with PhononTTSService._lock:
            if model_key not in PhononTTSService._models:
                PhononTTSService._models[model_key] = self._load_model()
        self.t, self._voices = PhononTTSService._models[model_key]
        # ptts does not document concurrent calls on one model, so calls take turns.
        self._inference_lock = self._get_inference_lock(IMPLEMENTATION_NAME)
        self.sample_rate = self.t.sample_rate

    def _load_model(self):
        try:
            import ptts
        except ImportError as exc:
            raise RuntimeError(
                "ptts is not installed. Install requirements.txt before starting the service."
            ) from exc

        default_voice = self.config.default_speaker or _DEFAULT_VOICE
        model_dir, voices_dir = ensure_phonon(default_voice)
        ptts.set_num_threads(_THREADS)
        tts = ptts.TTS(model_dir, lang="en", quant=_QUANT, device="cpu", voice_catalog=voices_dir)
        return tts, local_voices(voices_dir)

    def _resolve_phonon_voice(self, speaker: str | None) -> str:
        requested = (speaker or self.config.default_speaker or _DEFAULT_VOICE).strip()
        if requested.lower() in self._voices:
            return self._voices[requested.lower()]
        # Only voices already on disk are used: ptts would download any other
        # catalog voice at request time. The orchestrator may also send a voice
        # from another model (e.g. Kokoro's "af_heart").
        default = (self.config.default_speaker or _DEFAULT_VOICE).lower()
        fallback = self._voices.get(default) or next(iter(sorted(self._voices.values())))
        logger.warning("[PHONON] Voice %r is not in the local catalog; using %r", requested, fallback)
        return fallback

    def _prepare(self, text, language, speaker, instructions):
        normalized_text = self._validate_text(text)
        spoken_text = normalize_for_speech(normalized_text)
        if not spoken_text:
            raise ValueError("Input text contains no pronounceable characters")
        chosen_language, chosen_speaker = self._resolve_voice_request(language, speaker)
        if instructions:
            raise ValueError("Phonon does not support free-form voice instructions.")
        return spoken_text, chosen_language, self._resolve_phonon_voice(chosen_speaker)

    def synthesize(
        self,
        text: str,
        language: str | None = None,
        speaker: str | None = None,
        instructions: str | None = None,
    ) -> dict:
        spoken_text, chosen_language, voice = self._prepare(text, language, speaker, instructions)
        with self._inference_lock:
            audio = self.t.synth(spoken_text, voice=voice, seed=_SEED)
        audio = np.asarray(audio, dtype=np.float32).reshape(-1)
        return self._build_result(audio, self.sample_rate, voice, chosen_language, instructions)

    def synthesize_stream(
        self,
        text: str,
        language: str | None = None,
        speaker: str | None = None,
        instructions: str | None = None,
    ):
        spoken_text, chosen_language, voice = self._prepare(text, language, speaker, instructions)
        with self._inference_lock:
            with self.t.stream(spoken_text, voice=voice, seed=_SEED) as stream:
                for chunk in stream:
                    audio = np.asarray(chunk, dtype=np.float32).reshape(-1)
                    yield self._build_result(audio, self.sample_rate, voice, chosen_language, instructions)

    def get_model_info(self) -> dict:
        info = self._build_model_info(IMPLEMENTATION_NAME, self.t)
        info["supported_languages"] = [self.config.default_language]
        info["supported_speakers"] = sorted(self._voices.values())
        info["quant"] = getattr(self.t, "quant", _QUANT)
        return info


def create_service(config: TTSServiceConfig):
    return PhononTTSService(config)
