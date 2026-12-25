import torch


def normalize_device(device_name: str) -> str:
    n = device_name.strip().lower()
    if n == "cpu":
        return "cpu"
    if n in {"gpu", "cuda"}:
        if not torch.cuda.is_available():
            raise ValueError("Requested TTS device 'GPU' is not available to PyTorch.")
        return "cuda"
    raise ValueError(f"Unsupported PyTorch TTS device: {device_name}")


def resolve_dtype(dtype_name: str, *, cpu_fallback: bool = False) -> torch.dtype:
    dtype_map = {
        "float32": torch.float32, "fp32": torch.float32,
        "float16": torch.float16, "fp16": torch.float16,
        "bfloat16": torch.bfloat16, "bf16": torch.bfloat16,
    }
    dtype = dtype_map.get(dtype_name.lower(), torch.float32)
    if cpu_fallback and dtype in {torch.float16, torch.bfloat16}:
        return torch.float32
    return dtype


from components.tts.kokoro import kokoro_tts  # noqa: E402
from components.tts.phonon import phonon_tts  # noqa: E402
from components.tts.pytorch import parler_tts, qwen_tts, speecht5  # noqa: E402

# Kokoro (onnxruntime) and Phonon (ptts) run on the CPU and are runtime-independent,
# so they are offered under both runtime lists and selected purely by model name.
IMPLEMENTATIONS = [kokoro_tts, phonon_tts, qwen_tts, parler_tts, speecht5]

__all__ = ["IMPLEMENTATIONS", "normalize_device", "resolve_dtype"]