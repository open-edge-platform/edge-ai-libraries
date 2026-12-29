# How to Run Natively on Windows

This guide describes how the Chat Q&A Core sample application was run **natively on Windows**, without Docker or WSL. The backend runs as a plain Python process in a local virtual environment and the UI runs from the Vite development server.

The steps below were executed and verified on the following setup:

| Item | Value |
|---|---|
| OS | Windows 11 (x64) |
| CPU / GPU | Intel® Core™ Ultra X7 368H, Intel® Arc™ B390 (integrated), 64 GB RAM |
| Python | 3.12.16 (managed by `uv`) |
| `uv` | 0.14.0 |
| Node.js / npm | 26.15.1 / 11.21.3 |
| Model framework | OpenVINO™ toolkit (`MODEL_RUNTIME: "openvino"`) |
| Models | `BAAI/bge-small-en-v1.5`, `BAAI/bge-reranker-base`, `microsoft/Phi-3.5-mini-instruct` on CPU |

> [!NOTE]
>
> - This is a developer workflow, not a supported deployment path. The supported deployment is `docker compose` on Ubuntu as described in [Get Started](./get-started.md).
> - Only the OpenVINO™ toolkit framework was exercised. The Ollama framework was not tested natively; see [Known limitations](#known-limitations).
> - The application code assumes Linux `/tmp` paths. On Windows these resolve to `C:\tmp` on the system drive, which is what this guide relies on.

## Why this works

The backend already loads the embedding, reranker and LLM models in its own process through OpenVINO™ GenAI and Optimum Intel. The Docker image only adds Linux GPU/NPU driver packages, an nginx front door and a static UI build. None of that is needed on Windows:

- The Intel® GPU and NPU Windows drivers are used directly by OpenVINO™.
- The backend already allows cross-origin requests, so the UI can call it on its own port without nginx.
- [uv.lock](../../uv.lock) resolves for `win32` and ships `win_amd64` wheels for torch, OpenVINO™, OpenVINO™ GenAI, tokenizers, FAISS and pyarrow.

## Prerequisites

Install the following if they are not already on `PATH`. All of them can be installed per-user through `winget`:

```powershell
winget install --id Git.Git -e
winget install --id astral-sh.uv -e
winget install --id OpenJS.NodeJS.LTS -e
```

Open a new terminal afterwards so that `PATH` is refreshed. `uv` downloads a matching Python for you; no system-wide Python install is required.

> [!TIP]
>
> If your machine is behind a corporate proxy, set it for the commands in this guide. `git`, `uv`, `pip`, `huggingface_hub` and `npm` all honour `HTTP_PROXY`/`HTTPS_PROXY`:
>
> ```powershell
> $env:HTTP_PROXY  = "http://<proxy-host>:<port>"
> $env:HTTPS_PROXY = "http://<proxy-host>:<port>"
> $env:NO_PROXY    = "localhost,127.0.0.1"
> ```
>
> For the initial clone you can pass it to Git only once with `git -c http.proxy=http://<proxy-host>:<port> clone ...`.

## Step 1: Get the source

```powershell
git clone https://github.com/open-edge-platform/edge-ai-libraries.git
cd edge-ai-libraries\sample-applications\chat-question-and-answer-core
```

## Step 2: Create the Python environment

```powershell
uv python install 3.12
uv sync --no-dev --group openvino --no-install-project --python 3.12
```

This creates `.venv` in the project folder and installs the same dependency set the Docker image uses (`openvino` dependency group). It took about 40 seconds on the test machine; the largest downloads are `torch` (~116 MB) and `openvino` (~83 MB).

## Step 3: Provide the model configuration

The backend reads its configuration from `/tmp/model_config/default_model.yaml` (or `/tmp/model_config/config.yaml` if present). On Windows this is `C:\tmp\model_config\`.

```powershell
New-Item -ItemType Directory -Force C:\tmp\model_config | Out-Null
Copy-Item model_config\sample\openvino_template.yaml C:\tmp\model_config\default_model.yaml
```

Edit `C:\tmp\model_config\default_model.yaml` if you want different models or devices. The template runs all three models on `CPU`. To use the integrated GPU for the LLM, set `LLM_DEVICE: "GPU"` under `device_settings`. Gated Hugging Face models additionally need `HF_ACCESS_TOKEN` set in the environment.

## Step 4: Start the backend

```powershell
$env:PYTHONUNBUFFERED = "1"
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"
uv run --no-sync uvicorn app.server:app --host 127.0.0.1 --port 8890
```

> [!IMPORTANT]
>
> The Docker setup uses port `8888`. On the test machine that port was already taken by another application, so `8890` is used throughout this guide. Pick any free port and use the same value in Step 5.

On the **first start** the backend downloads the three models into `C:\tmp\model_cache` and converts them to OpenVINO™ IR before the API starts listening. Observed timings on the test machine:

| Phase | Time |
|---|---|
| Download `bge-small-en-v1.5` | ~20 s |
| Download `bge-reranker-base` | ~2.5 min |
| Download `Phi-3.5-mini-instruct` (7.6 GB) | ~5.5 min |
| Convert embedding and reranker | ~1.5 min |
| Convert LLM (second download of the weights, see [Known limitations](#known-limitations), then int8 compression) | ~6 min, of which compression is ~13 s |
| **Total first start** | **~20 min** |
| Subsequent starts (models cached) | **~1 s** |

The backend is ready when you see:

```text
INFO:     Application startup complete.
INFO:     Uvicorn running on http://127.0.0.1:8890 (Press CTRL+C to quit)
```

## Step 5: Start the UI

In a second terminal:

```powershell
cd edge-ai-libraries\sample-applications\chat-question-and-answer-core\ui
$env:VITE_BACKEND_URL = "http://localhost:8890"
npm ci --no-audit --no-fund
npm run dev
```

The UI reads the backend address from `VITE_BACKEND_URL`. The checked-in `ui\.env` contains the placeholder `APP_BACKEND_URL` that the Docker entrypoint patches with `sed`; a value set in the shell takes precedence over `.env`, so no file edits are required.

Open the URL that Vite prints, normally `http://localhost:5173/`. This replaces the `http://<host-ip>:8102` nginx address used by the Docker deployment.

> [!NOTE]
>
> If `npm` fails with *"running scripts is disabled on this system"*, your PowerShell execution policy blocks `npm.ps1`. Call `npm.cmd` instead (for example `npm.cmd ci`), or run the commands from `cmd.exe`.

## Verification

With the backend running, the API can be checked from a third terminal. `--noproxy "*"` keeps `curl` from sending local requests through a corporate proxy.

```powershell
curl.exe --noproxy "*" http://127.0.0.1:8890/health
# {"status":"Success","message":"Service is up and running."}

curl.exe --noproxy "*" http://127.0.0.1:8890/model
# {"status":"Success","llm_model":"microsoft/Phi-3.5-mini-instruct"}

# Ingest a document
curl.exe --noproxy "*" -F "files=@C:\path\to\document.txt" http://127.0.0.1:8890/documents

# Ask a question (body from a file avoids PowerShell quoting problems)
Set-Content -Path q.json -Value '{"input":"<your question>","stream":false}'
curl.exe --noproxy "*" -H "Content-Type: application/json" --data-binary "@q.json" http://127.0.0.1:8890/chat
```

In the test run a question against a one-paragraph `.txt` file was answered correctly in about 4 seconds on CPU. The UI loaded, listed the ingested file under **Manage Context** and streamed chat responses.

## Where things are stored

| Purpose | Location on Windows |
|---|---|
| Model configuration | `C:\tmp\model_config\default_model.yaml` |
| Hugging Face snapshots and converted OpenVINO™ models | `C:\tmp\model_cache\` |
| Uploaded documents | `C:\tmp\chatqna\documents\` |
| Duplicate Hugging Face cache used during conversion | `%USERPROFILE%\.cache\huggingface\hub\` |
| Python environment | `chat-question-and-answer-core\.venv\` |
| UI dependencies | `chat-question-and-answer-core\ui\node_modules\` |

## Known limitations

These were observed during the native run. They are properties of the current application code, not of Windows itself.

1. **Document names are returned as full Windows paths.** `GET /documents` returns `\tmp\chatqna\documents\<file>` instead of `<file>`, and the UI's **Manage Context** table shows the same string. The code extracts the file name with `split("/")`, which does not match the `\` separator used on Windows. Deleting a single document by name is affected by the same code path.
2. **Paths are not configurable.** The cache, document and configuration directories are private attributes in [config.py](../../app/config.py) and cannot be overridden with environment variables; `C:\tmp` is the only option.
3. **Model weights are downloaded twice on the first start.** The download step uses `cache_dir=/tmp/model_cache`, but the conversion step calls `from_pretrained(model_id)` without `cache_dir`, so the weights are fetched again into the default Hugging Face cache. The same happens inside the Docker container; it is only a first-run cost because the converted IR in `C:\tmp\model_cache\<model_id>` is reused afterwards.
4. **Text files are read with the system code page.** `TextLoader` is created without an encoding, so UTF-8 `.txt` files containing non-ASCII characters may fail to ingest or be garbled on Windows.
5. **Symlink warnings.** `huggingface_hub` warns that symlinks are unavailable unless Developer Mode is on. Caching still works, with some duplicated disk usage. `HF_HUB_DISABLE_SYMLINKS_WARNING=1` silences the warning.
6. **Ollama framework not tested.** The Ollama backend always starts its own `ollama serve`; if Ollama for Windows is already running, the second instance will fail to bind.
7. **`ui\.npmrc` contains empty `proxy=` and `https-proxy=` entries**, which make npm print *"invalid config"* warnings on every command. They are harmless.

## Stopping and cleaning up

- Press `Ctrl+C` in both terminals to stop the backend and the UI.
- Delete `C:\tmp\model_cache`, `C:\tmp\chatqna` and `%USERPROFILE%\.cache\huggingface\hub` to reclaim roughly 20 GB of model files.
- Delete `.venv` and `ui\node_modules` to remove the local environments.
