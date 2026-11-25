def normalize_device(device_name: str) -> str:
    n = device_name.strip().lower()
    if n in {"gpu", "cuda"}:
        return "GPU"
    if n == "npu":
        return "NPU"
    if n == "cpu":
        return "CPU"
    raise ValueError(f"Unsupported OpenVINO TTS device: {device_name}")


from components.tts.kokoro import kokoro_tts  # noqa: E402
from components.tts.phonon import phonon_tts  # noqa: E402
from components.tts.openvino import parler_tts, qwen_tts, speecht5  # noqa: E402

# Kokoro (onnxruntime) and Phonon (ptts) run on the CPU and are runtime-independent,
# so they are offered under both runtime lists and selected purely by model name.
IMPLEMENTATIONS = [kokoro_tts, phonon_tts, qwen_tts, parler_tts, speecht5]

__all__ = ["IMPLEMENTATIONS", "normalize_device"]