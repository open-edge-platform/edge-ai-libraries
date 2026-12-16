from components.asr.base_asr import BaseASR
import soundfile as sf
import librosa, time
import threading
import openvino_genai as ov_genai
import logging
from utils.ensure_model import get_asr_model_path
from utils.service_metrics import NativeDecode

logger = logging.getLogger(__name__)

# openvino_genai's WhisperPipeline wraps native OpenVINO infer requests that
# are not safe to reuse concurrently: parallel calls to generate() on the
# same pipeline instance raise "RuntimeError: Infer Request is busy".
# ASRComponent shares a single Whisper instance (class-level singleton)
# across all HTTP requests, so this lock serialises generate() calls —
# mirroring the fix applied to the openai-whisper backend.
_TRANSCRIBE_LOCK = threading.Lock()

class Whisper(BaseASR):
   def __init__(self, model_name="whisper-small", device="CPU", revision=None):
        logger.info(f"Loading Model: model name={model_name}, device={device}")
        # Must resolve the path for THIS instance's model_name, not the
        # global config.models.asr.name -- get_asr_model_path() without
        # arguments always resolves to the main/final config, which is wrong
        # when this instance is the preview pool's model (see
        # config.models.asr.preview / pipeline.py) and its name differs from
        # the final pool's.
        self.model_path = get_asr_model_path(model_name=model_name)
        self.model = ov_genai.WhisperPipeline( self.model_path, device=device)
        # On NPU, return_timestamps=True gives corrupted text (repeated short
        # fragments) or fails with "KV-Cache is full". Seen with OpenVINO
        # GenAI 2026.1 and 2026.3. Without timestamps the result has no
        # chunks, and transcribe() below returns one segment for the clip.
        self.return_timestamps = not str(device).strip().upper().startswith("NPU")

   def transcribe(self, audio_path: str, temperature: float = 0.0, language: str | None = None) -> dict:
        audio, sr = self._load_wav_mono_16k(audio_path)
        gen_kwargs = {"return_timestamps": self.return_timestamps}
        if language:
            gen_kwargs["language"] = language if language.startswith("<|") else f"<|{language}|>"
        audio_duration_s = len(audio) / sr if sr else None
        wait_start = time.perf_counter()
        with _TRANSCRIBE_LOCK:
            with NativeDecode(audio=audio_duration_s, wait_start=wait_start) as decode:
                result = self.model.generate(audio, **gen_kwargs)
        text = result.texts[0] if getattr(result, "texts", None) else ""
        segments = []
        if hasattr(result, "chunks") and result.chunks is not None:
            for seg in result.chunks:
                segments.append({
                    "start": float(seg.start_ts),
                    "end": float(seg.end_ts),
                    "text": seg.text
                })

        # OpenVINO GenAI can return text with no chunk timestamps for short
        # clips. kiosk-core's cumulative-session dedup keys off segments; with
        # none it falls back to the analyzer's cumulative flat text and
        # re-appends it on every chunk (transcript written twice). Guarantee a
        # segment whenever there is text so that dedup always applies.
        if not segments and text.strip():
            segments.append({"start": 0.0, "end": audio_duration_s or 0.0, "text": text})

        output = {
            "text": text,
            "segments": segments,
            # Per-call timings for the request metrics (utils/metrics.py).
            # ASRComponent removes this key before building its own output.
            "timings": {
                "inference_s": decode.inference_s,
                "queue_wait_s": decode.queue_wait_s,
                "audio_duration_s": audio_duration_s,
            },
        }
        # The language Whisper detected when none was requested ("<|ms|>" -> "ms").
        detected = getattr(result, "language", None)
        if not language and isinstance(detected, str) and detected.strip("<|> "):
            output["language"] = detected.strip("<|> ")
        return output
   
   def _load_wav_mono_16k(self, path):
    # load with soundfile and resample to 16 kHz if necessary
    audio, sr = sf.read(path, dtype='float32')
    if sr != 16000:
        audio = librosa.resample(audio, orig_sr=sr, target_sr=16000)
        sr = 16000
    # if stereo, average channels
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    return audio, sr
