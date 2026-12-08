def normalize_device(device_name: str) -> str:
    n = device_name.strip().lower()
    if n in {"gpu", "cuda"}:
        return "GPU"
    if n == "npu":
        return "NPU"
    if n == "cpu":
        return "CPU"
    raise ValueError(f"Unsupported OpenVINO TTS device: {device_name}")


def compile_properties() -> dict:
    """OpenVINO compile properties shared by the OpenVINO TTS backends.

    Sets ``CACHE_DIR`` from ``models.tts.ov_cache_dir`` so compiled models and
    GPU kernels (including per-input-shape kernels) persist across restarts.
    Returns no properties when the option is empty or the directory is not
    writable; an unwritable cache dir would otherwise fail compilation.
    """
    import logging
    import os

    from utils.config_loader import config

    cache_dir = getattr(config.models.tts, "ov_cache_dir", None)
    if not cache_dir:
        return {}
    log = logging.getLogger(__name__)
    try:
        os.makedirs(cache_dir, exist_ok=True)
    except OSError as exc:
        log.warning("OpenVINO cache disabled: cannot create %s (%s)", cache_dir, exc)
        return {}
    if not os.access(cache_dir, os.W_OK):
        log.warning("OpenVINO cache disabled: %s is not writable", cache_dir)
        return {}
    log.info("OpenVINO compile cache: %s", cache_dir)
    return {"CACHE_DIR": cache_dir}


from components.tts.kokoro import kokoro_tts  # noqa: E402
from components.tts.phonon import phonon_tts  # noqa: E402
from components.tts.openvino import parler_tts, qwen_tts, speecht5  # noqa: E402

# Kokoro (onnxruntime) and Phonon (ptts) run on the CPU and are runtime-independent,
# so they are offered under both runtime lists and selected purely by model name.
IMPLEMENTATIONS = [kokoro_tts, phonon_tts, qwen_tts, parler_tts, speecht5]

__all__ = ["IMPLEMENTATIONS", "compile_properties", "normalize_device"]