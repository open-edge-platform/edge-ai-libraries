# Architecture: One Code Base for Linux and Windows

This page describes how the Chat Q&A Core sample application is structured after the addition of the [Windows desktop app](./build-windows-desktop-app.md): a single application code base delivered through two platform-specific packagings. It records what was changed, why the changes were made the way they were, and the rules that keep the two deliveries from drifting apart.

## Summary

- `app/` (FastAPI backend) and `ui/` (React UI) are **the same files on both platforms**. There is no `Linux/` or `Windows/` copy of either.
- Linux is delivered as containers (`docker/`), Windows as an Electron desktop app with an NSIS installer (`desktop/`). Both consume `app/`, `ui/` and `uv.lock` unchanged.
- The backend changes needed for Windows were made as **defaults-preserving** changes: new environment variables with the old values as defaults, and platform-neutral replacements for Linux-only idioms. The container deployment reads nothing new.
- A fix in `app/` or `ui/` therefore reaches the container and the installer on their next build without porting.

## Before and after

### Before

The application code assumed the container layout and Linux conventions, so it could only run as packaged:

| Assumption | Where |
|---|---|
| Model cache, documents and configuration live under `/tmp/...` and cannot be moved | `app/config.py` (private attributes, no environment override) |
| Path separators are `/` | `app/chain.py` (`split("/")[-1]` to get a document name) |
| Text files are in the system encoding | `app/document.py` (`TextLoader` without an encoding) |
| The UI's backend address is patched into the built bundle at container start | `ui/env.sh` (`sed` replaces `APP_BACKEND_URL`) |
| The backend address, GPU/NPU device nodes and nginx front door are provided by `compose.yaml` | `docker/` |

Running natively on Windows was possible with a `C:\tmp` workaround (see [How to Run Natively on Windows](./run-natively-on-windows.md)) but surfaced the path and encoding problems in the UI.

### After

```
chat-question-and-answer-core/
├── app/            ─┐
├── ui/              ├── shared application code (platform-neutral)
├── model_config/    │
├── uv.lock         ─┘
│
├── docker/         ── Linux delivery: Dockerfile, compose.yaml, nginx
└── desktop/        ── Windows delivery: Electron, Express proxy, NSIS installer
```

| Concern | Linux (`docker/`) | Windows (`desktop/`) |
|---|---|---|
| Backend code | `app/` copied into the image | same `app/`, shipped as `resources\backend\app` |
| UI | `vite build` in the UI image; backend URL patched by `env.sh` at start | same `vite build`, run with `VITE_BACKEND_URL=/api` at build time |
| Dependencies | `uv sync --group openvino` from `uv.lock` | `pip install` from `requirements.txt` exported from the same `uv.lock` |
| Model configuration | `model_config/sample/*.yaml`, bind-mounted | same files, copied to the user data folder on first run |
| Python | Image base | Found on the machine or installed per-user with winget; venv in the user data folder |
| Storage | `/tmp/model_cache` etc. inside the container, volume-mounted | `%LOCALAPPDATA%\ChatQnACore\...`, selected through `CHATQNA_*` variables |
| Front door | nginx on 8102 joins UI and API | Express on a loopback port serves the UI and proxies `/api/*` |
| Process supervision | Docker | Electron main process (spawn, `/health` poll, tree-kill on quit) |
| GPU / NPU | Driver packages in the image, `/dev/dri` passthrough | Windows drivers used directly by OpenVINO™ |

## The backend changes and how they stay platform-neutral

Four changes were made in `app/`. Each one keeps the previous behaviour as its default.

| File | Change | Linux effect |
|---|---|---|
| [config.py](../../app/config.py) | `_CACHE_DIR`, `_TMP_FILE_PATH`, `_DEFAULT_MODEL_CONFIG`, `_MODEL_CONFIG_PATH` read `CHATQNA_MODEL_CACHE_DIR`, `CHATQNA_DOCUMENTS_DIR`, `CHATQNA_DEFAULT_MODEL_CONFIG`, `CHATQNA_MODEL_CONFIG_PATH`, defaulting to the old `/tmp/...` values | None: the variables are not set in the container |
| [chain.py](../../app/chain.py) | Document names via `os.path.basename` instead of `split("/")[-1]` | Identical result for `/`-separated paths |
| [document.py](../../app/document.py) | `TextLoader(encoding="utf-8", autodetect_encoding=True)` | UTF-8 was already the effective encoding in the image |
| [openvino_backend.py](../../app/openvino_backend.py) | `from_pretrained(..., cache_dir=cache_dir)` in the conversion step | Improvement: the model weights are downloaded once instead of twice on the first start |

The `desktop/` wrapper is the only place that sets the `CHATQNA_*` variables; it also sets `INDEX_DIR` (so the FAISS index persists across restarts) and `HF_HOME`. Nothing in `app/` knows that the desktop app exists.

### Why not a Windows copy of the backend

The Smart Classroom application in education-ai-suite keeps separate `Linux/` and `Windows/` backend trees. A comparison of the two at the time of writing showed 159 byte-identical files, 80 files with the same path but different content, and 64 files present on only one side; fixes are ported by hand with separate `[Linux]` and `[Windows]` commits. The approach here avoids that by keeping platform differences out of `app/` entirely and expressing them as environment variables set by the delivery layer.

## How the UI stays unchanged

The UI reads one build-time value, `VITE_BACKEND_URL` ([ui/src/config.ts](../../ui/src/config.ts)). The two deliveries give it different values but never touch the source:

- **Linux:** the Docker image is built with the placeholder `APP_BACKEND_URL` (from `ui/.env`) and `env.sh` rewrites it to the real host address when the container starts.
- **Windows:** [desktop/scripts/build-ui.cjs](../../desktop/scripts/build-ui.cjs) builds with `VITE_BACKEND_URL=/api`. The Express server in [desktop/electron/server.cjs](../../desktop/electron/server.cjs) serves the bundle and proxies `/api/*` to the backend, rewriting the prefix away. Because the UI and backend share one origin, the backend's port can be chosen at run time.

## Rules for keeping the deliveries aligned

1. **No platform checks in `app/` or `ui/`.** Differences in locations, ports or hosts are passed in by the delivery layer through environment variables or build-time variables.
2. **New paths get a `CHATQNA_*` variable with the container value as default.** The desktop app's [paths.cjs](../../desktop/electron/services/paths.cjs) is the single place that maps them to the user data folder.
3. **Dependencies change in `pyproject.toml` / `uv.lock` only.** The Dockerfile uses the lock directly; the desktop build exports it (`scripts/export-requirements.cjs`) at build time, so the pin set cannot diverge. The PyTorch CPU index, which `uv export` does not emit, is passed by [setup.cjs](../../desktop/electron/services/setup.cjs) as `--extra-index-url`.
4. **Use `os.path` / `pathlib` for anything derived from a path.** String operations on separators are what broke document listing and deletion on Windows.
5. **Specify encodings when reading text.**
6. **Platform-specific code lives in `docker/` or `desktop/`.** Both may change independently; neither may require a change in the other.

## What is still platform-specific

- `docker/`: Linux-only by nature (device passthrough, render group IDs, nginx).
- `desktop/`: Windows-only. The Electron and Python supervision pieces are portable, but Python discovery, the winget install step, `taskkill` and the NSIS installer are not.
- The Ollama runtime is wired into `docker/Dockerfile.ollama` but not into `desktop/`.

## Validation status

- Windows: unpackaged run and installed app verified end to end (environment creation, model start-up, upload, document listing and deletion, chat) as described in [How to Build and Install the Windows Desktop App](./build-windows-desktop-app.md#verification).
- Unit tests: 36 of 38 pass on Windows; the two failures are pre-existing Windows limitations of the tests themselves (an open `NamedTemporaryFile` cannot be deleted), not of the application.
- Linux: the Docker image was **not** rebuilt after these changes. The changes are default-preserving and covered by the same unit tests, but a container smoke test is the outstanding confirmation.
