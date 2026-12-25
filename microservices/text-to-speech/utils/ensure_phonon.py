"""Download and locate the Phonon 31M model and its voice catalog.

Phonon runs through ``ptts`` (Rust, CPU), independent of the OpenVINO/PyTorch
runtimes used by the other TTS backends. The model files and the one configured
voice are fetched once, at pinned revisions, into the shared models cache.

ptts fetches a catalog voice it does not have on first use. To keep that from
happening at request time, only voices whose file is already in the local
catalog are offered (see ``local_voices``).
"""
import json
import logging
import os

from utils.config_loader import config

logger = logging.getLogger(__name__)

MODEL_REPO = "gradium/phonon-31m-en"
MODEL_REVISION = "8f7a37c94a4c58b04c8287300c53f11d2e208eae"
MODEL_FILES = ("config.json", "tokenizer.json", "model.q8.gguf", "default-voice.safetensors")

VOICES_REPO = "gradium/phonon-voices"
VOICES_REVISION = "da6c9ec0d47be8df5c87c730a3aa97187f3229c3"
CATALOG_FILE = "voices.jsonl"


def base_dir() -> str:
    return os.path.join(config.models.tts.models_base_path, "phonon")


def model_dir() -> str:
    return os.path.join(base_dir(), "phonon-31m-en")


def voices_dir() -> str:
    return os.path.join(base_dir(), "phonon-voices")


def model_exists(output_dir: str | None = None) -> bool:
    base = output_dir or model_dir()
    return all(os.path.exists(os.path.join(base, name)) for name in MODEL_FILES)


def _fetch(repo_id: str, revision: str, filename: str, local_dir: str) -> None:
    if os.path.exists(os.path.join(local_dir, filename)):
        return
    from huggingface_hub import hf_hub_download

    logger.info("Downloading Phonon asset %s/%s@%s", repo_id, filename, revision[:8])
    hf_hub_download(repo_id=repo_id, filename=filename, revision=revision, local_dir=local_dir)


def _catalog_entries(catalog_dir: str) -> list[dict]:
    path = os.path.join(catalog_dir, CATALOG_FILE)
    with open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def local_voices(catalog_dir: str | None = None) -> dict[str, str]:
    """Map lower-case voice name to catalog name, for voices whose file is present."""
    catalog_dir = catalog_dir or voices_dir()
    found = {}
    for entry in _catalog_entries(catalog_dir):
        if os.path.exists(os.path.join(catalog_dir, entry["filename"])):
            found[entry["name"].lower()] = entry["name"]
    return found


def ensure_phonon(voice: str) -> tuple[str, str]:
    """Fetch the model and the named voice if absent; return ``(model_dir, voices_dir)``."""
    mdir, vdir = model_dir(), voices_dir()
    os.makedirs(mdir, exist_ok=True)
    os.makedirs(vdir, exist_ok=True)
    for filename in MODEL_FILES:
        _fetch(MODEL_REPO, MODEL_REVISION, filename, mdir)
    _fetch(VOICES_REPO, VOICES_REVISION, CATALOG_FILE, vdir)
    wanted = [e for e in _catalog_entries(vdir) if e["name"].lower() == voice.strip().lower()]
    if not wanted:
        raise ValueError(f"Phonon voice {voice!r} is not in the {VOICES_REPO} catalog.")
    _fetch(VOICES_REPO, VOICES_REVISION, wanted[0]["filename"], vdir)
    return mdir, vdir
