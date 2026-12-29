# Chat Q&A Core — Windows desktop app

A native Windows wrapper for the Chat Q&A Core sample application: an Electron window that supervises the Python backend and shows the unmodified web UI, packaged as a per-user NSIS installer. The approach follows the Smart Classroom Windows desktop app in [education-ai-suite](https://github.com/open-edge-platform/education-ai-suite).

Nothing in `app/` or `ui/` is specific to the desktop app. The backend is run from its source with a Python environment created on the user's machine, and the UI is the normal `vite build` served from a loopback port.

## How it works

```
Chat Q&A Core.exe (Electron)
 ├─ splash.html            progress page shown until the backend is healthy
 ├─ network.html           proxy dialog (first run when offline, Help → Network settings)
 ├─ services/proxy.cjs     saved HTTP/HTTPS/no-proxy setting, reachability probe, child env
 ├─ services/setup.cjs     Python 3.12/3.11 discovery (winget install if missing) → venv → pip install
 ├─ services/backend.cjs   <venv>\python -m uvicorn app.server:app --port <free port>
 └─ server.cjs             express: serves ui/dist, proxies /api/* → backend
```

| | Location |
|---|---|
| Installed app | `%LOCALAPPDATA%\Programs\chatqna-core-desktop\` (Electron, `resources\ui`, `resources\backend`) |
| Python environment | `%LOCALAPPDATA%\ChatQnACore\venv\` |
| Models (HF snapshots + OpenVINO IR) | `%LOCALAPPDATA%\ChatQnACore\model_cache\` |
| Uploaded documents / FAISS index | `%LOCALAPPDATA%\ChatQnACore\documents\`, `...\index\` |
| Model configuration | `%LOCALAPPDATA%\ChatQnACore\model_config\default_model.yaml` (edit, or add `config.yaml` next to it) |
| Proxy setting | `%LOCALAPPDATA%\ChatQnACore\proxy.json` |
| Logs | `%LOCALAPPDATA%\ChatQnACore\logs\setup.log`, `backend.log` |

The backend is told about these locations through the `CHATQNA_*` environment variables read by `app/config.py` (`CHATQNA_MODEL_CACHE_DIR`, `CHATQNA_DOCUMENTS_DIR`, `CHATQNA_DEFAULT_MODEL_CONFIG`, `CHATQNA_MODEL_CONFIG_PATH`) plus `INDEX_DIR` and `HF_HOME`. Upgrades replace only the install folder; the uninstaller asks whether to delete the data folder.

The UI is built with `VITE_BACKEND_URL=/api`, so the backend's port (chosen at run time) is never baked into the bundle.

## First run

1. **Network.** Probes pypi.org, download.pytorch.org and huggingface.co with the proxy in force (saved setting, else `HTTP_PROXY`/`HTTPS_PROXY` from the environment, else direct). If they are unreachable, a dialog asks for the HTTP proxy, HTTPS proxy and no-proxy list (pre-filled from the Windows proxy setting when there is one), with a **Test connection** button. The answer is saved to `%LOCALAPPDATA%\ChatQnACore\proxy.json` and can be changed later under **Help → Network settings…**. Start-menu launches do not see variables set in a terminal, which is why the setting is stored by the app.
2. **Python.** Looks for Python 3.12 or 3.11 (`py -0p`, `PATH`, `%LOCALAPPDATA%\Programs\Python`). If none is found, installs Python 3.12 per-user with `winget` — no administrator rights needed.
3. **Environment.** Creates the venv and installs `requirements.txt` (exported from `uv.lock` at build time) with pip, about 1.5 GB, then verifies the packages import. On later starts only a sub-second metadata check runs while the requirements hash matches.
4. **Configuration.** Copies `model_config/sample/openvino_template.yaml` to the data folder if no configuration exists.
5. **Backend.** The first start downloads and converts the three models (Phi-3.5-mini-instruct, bge-small, bge-reranker-base; about 8 GB download), which takes 10–20 minutes depending on bandwidth. Progress streams into the splash window.

Measured on the reference machine through a corporate proxy: 5.5 min for pip, 11.7 min for models, 17.5 min in total; later starts about 25 s.

Every child process (winget, pip, the backend) gets the proxy as `HTTP_PROXY`/`HTTPS_PROXY`/`NO_PROXY` plus `OPENVINO_TELEMETRY_OPTOUT=1` and `HF_HUB_DISABLE_TELEMETRY=1`. The telemetry opt-out matters: `openvino-telemetry` posts events when a Python process exits, and on a network without direct internet access each attempt waits for a TCP timeout, which stalled every Python process for 16 s to 2 minutes.

## Building

Prerequisites on the build machine: Node.js 20+, [uv](https://github.com/astral-sh/uv) (to export the lock file), and the UI dependencies (`npm ci` in `../ui`, done automatically if missing).

```powershell
cd sample-applications\chat-question-and-answer-core\desktop
npm install
npm run dist          # → release\ChatQnACore-<version>-setup.exe
```

`npm run dist` runs, in order: `scripts/export-requirements.cjs` (`uv export` → `build/requirements.txt`), `scripts/build-ui.cjs` (`vite build` with `VITE_BACKEND_URL=/api`), then `electron-builder --win nsis`.

Other scripts:

| Script | Purpose |
|---|---|
| `npm start` | Prepare assets and run the app unpackaged from this checkout |
| `npm run start:quick` | Run unpackaged without rebuilding the UI/requirements |
| `npm run pack` | Unpacked app in `release\win-unpacked` (no installer) |

> [!NOTE]
>
> - Recent npm versions do not run package install scripts by default. If `node_modules\electron\dist\electron.exe` is missing after `npm install`, run `node node_modules\electron\install.js`.
> - electron-builder downloads Electron and NSIS on first use; set `HTTPS_PROXY` if you are behind a proxy.
> - The build is unsigned. Add `win.signtoolOptions` to `electron-builder.yml` when a signing service is available.

## Installing

`ChatQnACore-<version>-setup.exe` installs for the current user (`/S` for silent). Uninstall from *Apps & Features*; the uninstaller offers to delete `%LOCALAPPDATA%\ChatQnACore` (roughly 20 GB with the default models).

## Running from a checkout

`npm start` uses the backend source and `ui/dist` from this checkout but the same data folder as the installed app, so the venv and models are shared. Set `CHATQNA_USERDATA` to use a different folder, or `CHATQNA_HOME` to run another backend checkout.

## Limitations

- Windows only (x64). The Electron and Python pieces are portable, but the installer, Python discovery and winget step are Windows-specific.
- OpenVINO runtime only; the Ollama backend is not wired up.
- Changing the model configuration requires restarting the app.
