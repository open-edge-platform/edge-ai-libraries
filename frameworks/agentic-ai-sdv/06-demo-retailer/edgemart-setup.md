> **DEMO ONLY — NOT FOR PRODUCTION USE.** These materials are for
> demonstration/evaluation only; use synthetic data in isolated test environments,
> and do not connect to live business/payment systems or use real sensitive data.

# EdgeMart Deployment Guide

**Point-of-Sale simulator with agentic LLM control via MCP**

For any Linux host that already runs vLLM and Hermes Agent.

---

This guide takes a machine that already has **vLLM** serving a model and **Hermes Agent** installed, and brings up the complete EdgeMart stack on it: a web POS, dual databases, a 3D store simulator, and two MCP servers that let the agent query sales data and monitor café tables in real time.

Everything except Hermes itself runs in Docker (or Podman emulating the Docker CLI). Follow the ten steps in order; each ends with a command whose expected output is shown, so you can confirm progress before moving on. Total time is roughly 20 minutes, most of it spent on the first image build.

> **Podman users — read Step 4 carefully.** If `docker compose` prints `Emulate Docker CLI using podman`, do **not** run `docker compose up --build`. Build images with `docker build` (see Step 4, Path A) or `npm` / `apk` will fail inside compose with timeouts.

> **Placeholders.** Text in angle brackets is yours to substitute. `<VLLM_PORT>` is the port vLLM listens on (commonly 8000). `<MODEL_ID>` is the model identifier vLLM reports. `<DB_PASSWORD>` and `<SHARED_SECRET>` are values you invent. This guide installs to `/opt/edgemart` — any path works, just keep it consistent.

---



## 1. What You Are Deploying

EdgeMart is a two-in-one retail simulation: a **Grocery** supermarket and a **Café**, each with its own database, product catalogue and 3D floor plan. You switch between them from a toolbar toggle. Its purpose is to give an LLM agent a realistic business to operate against, with live data produced by the simulator rather than a static fixture set.

Three things run side by side. The **Docker stack** serves the UI and REST API and owns the data. **Hermes Agent** runs the reasoning loop against your vLLM model. The **MCP servers** sit between them, exposing the database and table-tracking state as callable tools.

### Request flow

```
      Browser
         |  HTTP + Server-Sent Events
         v
  +---------------------+        nginx serves the Angular bundle and
  |  frontend  :8088    |        reverse-proxies /api/ to the backend (host port; default 8088 for rootless Podman)
  +----------+----------+
             |
             v
  +---------------------+        Express API. Picks one of two Postgres
  |  backend   :3000    |        pools per request, from the X-Experience
  +--+-------+-------+--+        header sent by the browser.
     |       |       |
     |       |       +--------> POST /api/chat  ---+
     v       v                                     |  proxied, streamed back as SSE
 +--------+ +--------+                             v
 |postgres| |  mqtt  |                    +------------------+
 | :5432  | | :1884  |                    |  Hermes Agent    |
 +--------+ +--------+                    |  gateway :3001   |
     ^           ^                        +--------+---------+
     |           |                                 |  spawns over stdio
     |           |                                 v
     |           |                     +-----------------------------+
     +-----------+---------------------+  mcp-server.js  (POS tools) |
                                       |  mcp-table-status.js        |
                                       +--------------+--------------+
                                                      |
                                                      v
                                            +--------------------+
                                            |  vLLM  + your      |
                                            |  model  :<PORT>    |
                                            +--------------------+
```

The MCP servers read the same Postgres and MQTT that the backend uses, which is how the agent sees the simulator's live activity.

### Containers brought up by Docker Compose


| Service    | Image                 | Port       | Role                                             |
| ---------- | --------------------- | ---------- | ------------------------------------------------ |
| `frontend` | built locally         | 8088 (loopback listener) | Angular UI, plus nginx reverse proxy for `/api/` |
| `backend`  | built locally         | 3000       | Express REST API, chat proxy, metrics stream     |
| `postgres` | `postgres:16-alpine`  | 5432       | Two databases: `pos_grocery` and `pos_cafe`      |
| `mqtt`     | `eclipse-mosquitto:2` | 1884, 9001 | Message bus carrying table-state events          |
| `qmmd`     | `edgemart-qmmd:latest` (see Step 4) | 9101 | Intel GPU metrics. Built **outside** Compose. Optional |


Not containerized: Hermes Agent and the two MCP servers. Hermes launches each MCP server as a child process and communicates over stdin/stdout, so the server has to be reachable from wherever Hermes runs. Since Hermes is installed natively on your host, the MCP servers are too. [Section 6](#6-alternative-containerized-mcp-servers) shows how to containerize them anyway if you would rather not install Node.js on the host.

All demo access is local to this Linux host. Backend and frontend use host
networking and bind explicitly to `127.0.0.1`; this gives them access to
loopback-only host services but removes their network namespace isolation.
PostgreSQL and MQTT keep container networking and publish only to `127.0.0.1`.
Use `http://localhost:8088` in a browser on the demo machine; direct LAN access
is intentionally unavailable. See the [networking and migration checklist](README.md#loopback-only-networking)
for existing installs and listener verification. An optional voice service on
8095 is not installed or launched by `install.sh`; if supplied separately, its
listener must also bind to loopback.

---



## 2. Prerequisites

Confirm all six before you start. The two marked **critical** cause failures that surface late and look like unrelated bugs.


| Requirement                                         | Check with               | Notes                                                                                 |
| --------------------------------------------------- | ------------------------ | ------------------------------------------------------------------------------------- |
| Docker Engine 24+ **or** Podman 4+ with Compose v2   | `docker compose version` | If you see `Emulate Docker CLI using podman`, use **Step 4 Path A** — not `compose up --build`. |
| vLLM serving a model                                | `curl .../v1/models`     | Verified properly in Step 2.                                                          |
| **Critical:** model context window 64K or more      | vLLM `--max-model-len`   | Hermes refuses anything smaller. Restart vLLM with `--max-model-len 65536` if needed. |
| Hermes Agent v0.14 or newer                         | `hermes --version`       | Installed and on PATH.                                                                |
| Node.js 20+ on the host                             | `node --version`         | Needed to run the MCP servers. Avoidable via Section 6.                               |
| **Critical:** ports 8088, 1884, 3000, 3001, 5432 free | `ss -ltnp`               | UI default is **8088** (`FRONTEND_HOST_PORT` in `.env`). Use `80` only with rootful Docker/Podman. |


> **On GPU sizing.** vLLM and this stack coexist happily — EdgeMart is I/O-bound and needs no accelerator. Just leave vLLM enough VRAM for the model plus its KV cache at the full 64K context you configured, since the agent's tool-heavy prompts do grow long.

> **Node version on Ubuntu.** The distro package (`apt install nodejs`) is Node **18** on Ubuntu 24.04 — below the 20+ requirement. Install 20 from NodeSource before Step 5:
> ```bash
> curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
> sudo apt-get install -y nodejs   # replaces system node; bundles its own npm
> node --version                   # expect v20.x
> ```
> Use bare `command: node` in the MCP config (Step 5) only if the Node on **Hermes's** PATH is 20+. If you keep an older Node elsewhere (e.g. via nvm), point the config at the absolute v20 binary path instead — Hermes resolves `node` from its own environment when it spawns the server.

---



## 3. Deployment

Ten steps, in order. Steps 1 to 4 stand up the application; steps 5 to 7 wire Hermes; steps 8 to 10 verify and populate it.

### Step 1 — Clone the repository

```bash
sudo mkdir -p /opt/edgemart && sudo chown "$USER" /opt/edgemart
git clone <YOUR_REPO_URL> /opt/edgemart
cd /opt/edgemart
```

Every later command assumes you are in this directory unless stated otherwise. Note the absolute path — Step 5 needs it.

### Step 2 — Verify vLLM and capture the model ID

```bash
curl http://localhost:<VLLM_PORT>/v1/models
```

You will get JSON containing a `data` array. Copy the `id` field **verbatim** — that is your `<MODEL_ID>` for Step 6. It is usually the full repository path, for example `Qwen/Qwen3-32B`, not a short nickname.

> **Most common failure.** A mistyped or abbreviated model ID. Hermes forwards it to vLLM unchanged and vLLM rejects the request, which surfaces in the Agent tab as an opaque gateway error. Copy and paste it.



### Step 3 — Create the environment file

Docker Compose reads `.env` from the project root. The PostgreSQL username is
`demo`; provide a unique, strong `DB_PASSWORD` yourself. It is stored as
unencrypted text in `.env` and passed to containers as an environment variable.
The installer does not generate or hard-code this password. Restrict access to
the file (`chmod 600`) and never commit or share it. The Hermes key is also a
secret and is reused in later steps.

The demo credential convention applies to the PostgreSQL username (`demo`),
not to password or API-key values. Use strong, operator-provided credentials
unique to this demo deployment; never reuse personal, corporate, or production
credentials. Do not hard-code passwords or API keys in source code. Mosquitto
intentionally remains anonymous and unencrypted for this local demo, with no
broker username or password. Keep services loopback-only and do not use real
customer, payment, or sensitive data. This configuration is not for production.

```bash
cat > /opt/edgemart/.env <<'EOF'
DB_PASSWORD=<DB_PASSWORD>
CAFE_TABLE_COUNT=15
HERMES_API_KEY=<SHARED_SECRET>
EOF

chmod 600 /opt/edgemart/.env
```


| Variable           | Purpose                                                                              |
| ------------------ | ------------------------------------------------------------------------------------ |
| `DB_PASSWORD`      | Required password for PostgreSQL user `demo`; no default. Stored as plaintext in `.env` and reused in Step 5. |
| `CAFE_TABLE_COUNT` | Tables the tracking service manages. Keep 15 to match the 3D café scene.             |
| `HERMES_API_KEY`   | Shared secret you invent. Must equal `API_SERVER_KEY` in Step 7 (not from Nous/OpenAI). |

> Compose also sets `HERMES_GATEWAY_URL` (default `http://127.0.0.1:3001`).
> Keep Hermes on this host with `API_SERVER_HOST=127.0.0.1`.




### Step 4 — Build and start the stack

#### Which build path?

| You see this when you run `docker compose …` | Use |
| --------------------------------------------- | --- |
| `Emulate Docker CLI using podman`             | **Path A (Podman)** below — required |
| No Podman message; Docker Engine / Docker Desktop | **Path B (Docker Engine)** below |

> **Do not mix them.** On Podman, **`docker compose up --build -d` looks like the right command but usually fails** (backend `npm ETIMEDOUT`, or qmmd `apk` / `eudev-dev` errors). Build with **`docker build`** first, then start with **`docker compose up -d`** only (**no `--build`**).

---

#### Path A — Podman (copy this block)

> **First, rootless Podman needs a systemd user session.** On a headless/minimal host with no interactive login (SSH-into-service accounts, freshly provisioned boxes), rootless Podman fails **every** build and run with `sd-bus call: Permission denied` / `did not get container create message from subprocess: EOF`. The root cause is a missing user session: no `/run/user/<UID>`, and `systemctl --user` reports `Failed to connect to bus`. Fix it once, before building:
> ```bash
> # pam_systemd.so is what creates /run/user/<UID> and the user bus; it is
> # absent on minimal images. Without it the user manager cannot start.
> dpkg -l libpam-systemd >/dev/null 2>&1 || sudo apt-get install -y libpam-systemd
> sudo loginctl enable-linger "$USER"          # persistent user manager (survives logout)
> sudo systemctl restart "user@$(id -u).service"
> ls /run/user/$(id -u)                        # should now exist (bus, systemd/…)
> ```
> Because this shell is not a login session, every `docker`/`podman`/`docker compose` command below also needs `XDG_RUNTIME_DIR` pointed at that directory. Export it once per shell:
> ```bash
> export XDG_RUNTIME_DIR=/run/user/$(id -u)
> ```
> A fresh SSH login sets `XDG_RUNTIME_DIR` automatically once `libpam-systemd` is installed, so this export is only needed in sessions that lack it.

Run from the project root. First build can take several minutes (Angular + Rust if qmmd is enabled).

```bash
cd /opt/edgemart

# 1) Build every local image (compose will NOT build these reliably on Podman)
docker build -t edgemart-backend ./backend
docker build -t edgemart-frontend ./frontend
./qmmd/build-image.sh          # skip if you commented out qmmd: in docker-compose.yml

# 2) Start the stack — do NOT pass --build
docker compose up -d
```

Optional GPU metrics: `./qmmd/build-image.sh` tags `edgemart-qmmd:latest`. Compose does not build qmmd. Without Intel GPU hardware, comment out the `qmmd:` block in `docker-compose.yml` and omit that line.

> **Make sure `docker compose up -d` reuses the images you just built.** The `backend` and `frontend` services declare only `build:` (no `image:`). podman-compose then derives its own image name (e.g. `localhost/edgemart_backend`) rather than the `edgemart-backend` tag from `docker build`, and may try to build inside compose — the very thing that fails on Podman. Add an explicit `image:` line to each so compose picks up the pre-built tag:
> ```yaml
>   backend:
>     image: edgemart-backend      # add this
>     build:
>       context: ./backend
>   frontend:
>     image: edgemart-frontend     # add this
>     build:
>       context: ./frontend
> ```

The UI listens on **http://localhost:8088/** on the demo host. To use a different
unprivileged local port, set `FRONTEND_HOST_PORT` and update `SNAPSHOT_BASE_URL`
in the backend and MCP settings to match.

---

#### Path B — Docker Engine

```bash
cd /opt/edgemart
./qmmd/build-image.sh          # optional; skip if qmmd is disabled
docker compose up --build -d
```

Compose builds `frontend` and `backend` and pulls `postgres` and `mqtt`. You still build **qmmd** separately (`build-image.sh`) because it is not in the compose `build` section.

---

#### After the stack is up

```bash
docker compose ps                        # every service Up; backend healthy
curl http://localhost:3000/api/health    # {"status":"ok","timestamp":"..."}
```

Now open `http://localhost:8088/` in a browser on the demo host. The POS page
should list products with prices. If it loads but shows none, the backend
cannot reach Postgres — check `docker compose logs backend`.

#### If the qmmd container crash-loops or never starts

**Missing image:** `Error: ... edgemart-qmmd:latest ...` means you have not run `./qmmd/build-image.sh` yet (or the tag was removed).

**Crash-loop after start:** That service reads Intel GPU telemetry via [qmmd](https://github.com/ulissesf/qmassa) (the metrics panel shows **“qmassa not available”** when the backend cannot scrape it). It needs an Intel GPU (`/dev/dri`), privileged access, and host networking on port **9101**. On **rootless Podman**, the compose-managed `qmmd` service often exits with `Permission denied` finding DRM devices — this is because podman-compose cannot pass `--group-add keep-groups`, so the container drops your host `video`/`render` group membership and can't read `/dev/dri`. Stop it (`docker compose stop qmmd`) and start with **`./qmmd/run-rootless-podman.sh`** instead (that script adds the flag), then confirm `curl -s http://127.0.0.1:9101/metrics | head`. Cleanest is to comment out the `qmmd:` block in `docker-compose.yml` so compose never manages it, and always start qmmd via the script. Without Intel GPU hardware, comment out the whole `qmmd:` block. CPU and memory metrics still work when GPU is unavailable.

### Step 5 — Install MCP dependencies and register the servers

Hermes spawns MCP servers itself over stdio, so it needs them on the host filesystem rather than inside a container. Install the backend's Node dependencies:

```bash
cd /opt/edgemart/backend
npm install --production
```

Then add this to `~/.hermes/config.yaml`. If an `mcp_servers:` key already exists, merge these two entries into it rather than adding a second key.

```yaml
mcp_servers:
  edgemart-pos:
    command: node
    args:
      - /opt/edgemart/backend/src/mcp-server.js
    env:
      DB_HOST: localhost
      DB_PORT: "5432"
      MCP_DB_NAME: pos_cafe
      DB_USER: demo
      DB_PASSWORD: "<DB_PASSWORD>"

  edgemart-table-status:
    command: node
    args:
      - /opt/edgemart/backend/src/mcp-table-status.js
    env:
      MQTT_BROKER_URL: mqtt://localhost:1884
      CAFE_TABLE_COUNT: "15"
      SNAPSHOT_BASE_URL: http://localhost:8088
      VISION_MODEL_URL: http://localhost:<VLLM_PORT>/v1/chat/completions
      VISION_MODEL_NAME: <MODEL_ID>
```

`localhost` is correct here: Compose publishes Postgres on 5432 and MQTT on 1884 (`MQTT_HOST_PORT`; 1883 is left to any host mosquitto) to the host, so a host process reaches the containers that way. `DB_PASSWORD` must match Step 3 exactly. The POS MCP server follows the UI's Grocery/Café toggle on its own (it asks the backend at `EDGEMART_API_URL` which experience is active, then queries `GROCERY_DB_NAME`/`CAFE_DB_NAME`); `MCP_DB_NAME` is only the fallback used when that backend is unreachable. The table tools are café-only either way.

> **Table snapshot vision analysis (required for the `get_table_snapshot` tool).** The `edgemart-table-status` server exposes a `get_table_snapshot` tool that returns a table's camera image plus a vision-derived status (clean/occupied/dirty). When invoked, the **MCP process itself** fetches the image and calls a vision model, so it needs three extra env vars — and they must live here in the Hermes config, because Hermes (not Compose) launches this process:
>
> | Var | Value on this box | Meaning |
> | --- | --- | --- |
> | `SNAPSHOT_BASE_URL` | `http://localhost:8088` | Where the MCP fetches snapshot images. This is the **frontend** host port (`FRONTEND_HOST_PORT`, default 8088), which serves `/assets/snapshots/*.png`. |
> | `VISION_MODEL_URL` | `http://localhost:<VLLM_PORT>/v1/chat/completions` | OpenAI-compatible chat endpoint of a vision model. Reusing your vLLM instance is fine **if the model accepts images**. |
> | `VISION_MODEL_NAME` | `<MODEL_ID>` | The model name to request (same value as Step 2/6). |
>
> `./install.sh` fills all three in for you, pointing them at the model it is already serving — there is no separate vision-only server to start. Set them by hand only when the frontend port, vLLM port, or model name differ from what `install.sh` deployed, or when the vision model runs elsewhere. If the configured model is **not** vision-capable, `get_table_snapshot` still returns the image and gracefully degrades the analysis line to the table's last known MQTT status (`... (vision unavailable)`). Verify vision support with (this sends the image as a base64 data URI, exactly as the tool does):
> ```bash
> IMG=$(curl -s http://localhost:8088/assets/snapshots/default.png | base64 -w0)
> curl -s http://localhost:<VLLM_PORT>/v1/chat/completions -H 'Content-Type: application/json' -d "{
>   \"model\":\"<MODEL_ID>\",
>   \"messages\":[{\"role\":\"user\",\"content\":[
>     {\"type\":\"text\",\"text\":\"Reply with the single word OK if you can see an image.\"},
>     {\"type\":\"image_url\",\"image_url\":{\"url\":\"data:image/png;base64,$IMG\"}}]}],
>   \"max_tokens\":8}"
> ```
> A normal completion means images work; an error mentioning image content (e.g. `cannot identify image file`) means the served model is text-only.

#### Smoke-test before involving Hermes

```bash
cd /opt/edgemart/backend
MCP_DB_NAME=pos_cafe DB_PASSWORD=<DB_PASSWORD> node src/mcp-server.js
```

A healthy server sits silent on stdio, printing nothing. Press Ctrl-C to exit. A stack trace mentioning authentication means the password does not match Step 3; one mentioning `ECONNREFUSED` means the Postgres container is not running or not publishing its port.

### Step 6 — Point Hermes at your vLLM model

```bash
hermes model
```

In the interactive selector choose **Custom Endpoint** and supply:


| Field    | Value                                                                  |
| -------- | ---------------------------------------------------------------------- |
| Base URL | `http://localhost:<VLLM_PORT>/v1`                                      |
| API Key  | Any non-empty string. vLLM ignores it unless started with `--api-key`. |
| Model    | The `<MODEL_ID>` you captured in Step 2, character for character.      |


> **Note the URL suffix.** vLLM serves an OpenAI-compatible API under `/v1`. Some other local servers differ — OpenVINO Model Server uses `/v3`, for instance — so if you later swap backends, revisit this field.



### Step 7 — Enable the Hermes HTTP API (for EdgeMart)

EdgeMart talks to the **gateway HTTP API** (`/v1/chat/completions`), not Telegram/WhatsApp/TUI and **not** `hermes proxy` (Nous Portal on :8645). You need the **API server** on port **3001**.

Add to `~/.hermes/.env` (create keys yourself — same string in both places):

```env
API_SERVER_ENABLED=true
API_SERVER_PORT=3001
API_SERVER_HOST=127.0.0.1
API_SERVER_KEY=<SHARED_SECRET>
```

Use the **same** `<SHARED_SECRET>` as `HERMES_API_KEY` in Step 3. Supply a strong,
operator-provided key of at least 16 characters accepted by Hermes; EdgeMart
does not generate keys or provide fallback credentials.

This is a demo deployment, not a production security boundary. The PostgreSQL
password is stored as plaintext in `.env`; the Mosquitto broker permits
anonymous connections over unencrypted MQTT/WebSocket; and local inference
endpoints do not require authentication. Do not expose these services to an
untrusted network.

The frontend serves plain HTTP, with no TLS certificate generation. Restrict the
demo and gateway to this host's loopback interface; HTTP does not encrypt the
backend's Hermes bearer token. For microphone recording, open
`http://localhost:8088/` on the demo host. Browsers generally block microphone
access through HTTP LAN-IP URLs. Local inference endpoints must accept requests
without authentication.

> **Two settings that must be exact.**
> `API_SERVER_HOST` **must be** `127.0.0.1`. The backend uses host networking
> and reaches Hermes at `http://127.0.0.1:3001`.
> `API_SERVER_KEY` **must equal** `HERMES_API_KEY` from Step 3, or chat returns 401.

Apply and restart the gateway (pick how you run Hermes):

```bash
# If you use the user systemd service (common on Linux):
hermes gateway restart

# Or foreground / tmux:
hermes gateway run
```

`hermes gateway restart` may warn that the service **did not become active within 60s** while Telegram or other platforms retry on a corporate network. That can be normal. Confirm the API with:

```bash
ss -ltnp | grep 3001
curl -s http://127.0.0.1:3001/health
```

You want **HTTP 200** and **`127.0.0.1:3001`** in `ss` output, not `0.0.0.0`,
`*` or `[::]`.

### Step 8 — Restart backend after Hermes and `.env` changes

EdgeMart reads `HERMES_API_KEY` / `HERMES_GATEWAY_URL` when the **backend container** starts:

```bash
cd /opt/edgemart
docker compose up -d backend
```

If you changed only `~/.hermes/.env`, restart Hermes (Step 7) first, then the backend.

### Step 9 — Verify end to end

Run these in order. Each isolates one link in the chain, so the first one that fails tells you where the problem is.

```bash
# 1. Gateway is alive
curl http://localhost:3001/health
#    -> {"status":"ok"}

# 2. Authentication works and the model is registered
curl http://localhost:3001/v1/models -H "Authorization: Bearer <SHARED_SECRET>"
#    -> JSON listing the hermes-agent model. A 401 means the keys differ (Step 7).

# 3. The backend container can reach Hermes, and MQTT is connected
curl http://localhost:3000/api/chat/status
#    -> hermes.reachable must be true
#    -> tableService.connected must be true
```

Then in the browser: switch to the **Café** experience using the toolbar toggle, open the **Agent** tab, and check for a green connection indicator. Ask it *"which tables need cleaning?"* — you should see a `get_dirty_tables` tool call in the response.

> **If** `tableService.connected` **is false.** Stop and fix this before demonstrating anything. The backend and the MCP table server are separate processes holding separate in-memory copies of table state, and MQTT is the only thing that keeps them in agreement. With the broker down, the simulator's events reach only the backend, and the agent will confidently report every table clean. It is a wrong answer, not an error message. See [Section 7](#7-troubleshooting).



### Step 10 — Generate data to query

The databases ship with products and staff but **no transactions**, so sales questions return zeros until something trades. Two ways to fix that:

- **Quick.** Flip the **Sim** toggle in the toolbar. The backend begins generating random transactions on a timer.
- **Better for a demo.** Open the **Simulator** tab and let the 3D scene run. Customers shop and check out, producing transactions; on the café scene they also sit at tables and leave them dirty, which drives the table-status pipeline the agent reads.

Give it a minute of simulated trading, then ask the agent about today's top sellers. Useful prompts once data exists:

```text
What were the top selling products today?
Which tables are dirty right now?
Show me revenue by category for yesterday.
How many transactions came from the simulator versus the POS?
```

---



## 4. Verification Checklist

A green result in every row means the deployment is complete.


| #   | Check                                 | Expected                                 |
| --- | ------------------------------------- | ---------------------------------------- |
| 1   | `docker compose ps`                   | Core services Up; backend healthy. `qmmd` optional — may be absent or restarting without Intel GPU |
| 2   | `curl localhost:3000/api/health`      | `{"status":"ok"}`                        |
| 3   | Local browser at `http://localhost:8088/` | POS page lists products with prices |
| 4   | `curl localhost:3001/health`          | `{"status":"ok"}`                        |
| 5   | `curl localhost:3000/api/chat/status` | `hermes.reachable: true`                 |
| 6   | Same call, second field               | `tableService.connected: true`           |
| 7   | Agent tab indicator                   | Green                                    |
| 8   | Ask the agent a sales question        | A tool call appears, with real numbers   |


---



## 5. Environment Variable Reference

Set in the project-root `.env` unless noted. `docker-compose.yml` supplies
loopback URLs for the host-networked backend.


| Variable             | Default                            | Description                                                                         |
| -------------------- | ---------------------------------- | ----------------------------------------------------------------------------------- |
| `DB_PASSWORD`        | Required; no default               | Operator-provided password for PostgreSQL user `demo`; stored as plaintext in `.env`, must match the MCP config in Step 5. |
| `CAFE_TABLE_COUNT`   | `15`                               | Tracked café tables (9 floor plus 6 bar).                                           |
| `HERMES_API_KEY`     | Required; no default               | Operator-provided key; must equal Hermes `API_SERVER_KEY`.                          |
| `HERMES_GATEWAY_URL` | `http://127.0.0.1:3001` | Local Hermes gateway reached by the host-networked backend. |
| `QMMD_URL`           | `http://127.0.0.1:9101` | Intel GPU metrics endpoint. Ignored when unreachable. |
| `MQTT_HOST_PORT`     | `1884`                             | Host loopback port for container port 1883; avoids a host mosquitto on 1883. Backend uses `mqtt://127.0.0.1:<port>`; host MCP uses `mqtt://localhost:<port>`. |
| `MCP_DB_NAME`        | `pos_grocery`                      | Fallback database for the POS MCP server when the backend can't be reached. Per-server, in the Hermes config. |
| `GROCERY_DB_NAME` / `CAFE_DB_NAME` | `pos_grocery` / `pos_cafe` | **Hermes config only** (`edgemart-pos` env). Databases the POS MCP server switches between as the UI toggles experience. |
| `EDGEMART_API_URL`   | `http://localhost:3000`            | **Hermes config only** (`edgemart-pos` env). Backend the MCP server asks which experience is active. |
| `FRONTEND_HOST_PORT` | `8088` | Nginx loopback listener port. If changed, also update `SNAPSHOT_BASE_URL` in the demo environment and MCP settings. |
| `SNAPSHOT_BASE_URL`  | `http://127.0.0.1:8088`            | Loopback HTTP base URL for table images. Match the frontend port in both backend and MCP settings. |
| `VISION_MODEL_URL`   | `http://localhost:<VLLM_PORT>/v1/chat/completions` | OpenAI-compatible endpoint that analyzes table camera frames. `install.sh` points this at the **active model** it serves; set it to override. |
| `VISION_MODEL_NAME`  | served-model-name of the active model | Model requested for image analysis. Derived from the active model by `install.sh`. |
| `VISION_TIMEOUT_MS`  | `60000`                            | Optional. Timeout for the image fetch and vision call.                              |
| `PORT`               | `3000`                             | Backend listen port.                                                                |


---



## 6. Alternative: Containerized MCP Servers

Use this variant if you cannot install Node.js on the host. It replaces Step 5.
The backend still needs PostgreSQL's loopback-published host port.

The backend image already contains both MCP scripts, so you can run a long-lived container from it and have Hermes `docker exec` into it. Add this service to `docker-compose.yml`:

```yaml
  mcp:
    build:
      context: ./backend
    container_name: pos-mcp
    restart: unless-stopped
    environment:
      DB_HOST: postgres
      DB_PORT: 5432
      DB_USER: demo
      DB_PASSWORD: ${DB_PASSWORD:?Set DB_PASSWORD in .env or the environment}
      GROCERY_DB_NAME: pos_grocery
      CAFE_DB_NAME: pos_cafe
      MQTT_BROKER_URL: mqtt://mqtt:1883
      CAFE_TABLE_COUNT: ${CAFE_TABLE_COUNT:-15}
    command: ["sleep", "infinity"]
    depends_on:
      postgres:
        condition: service_healthy
      mqtt:
        condition: service_started
```

Then use these `mcp_servers` entries instead:

```yaml
mcp_servers:
  edgemart-pos:
    command: docker
    args:
      - exec
      - -i
      - -e
      - MCP_DB_NAME=pos_cafe
      - pos-mcp
      - node
      - /app/src/mcp-server.js

  edgemart-table-status:
    command: docker
    args:
      - exec
      - -i
      - pos-mcp
      - node
      - /app/src/mcp-table-status.js
```

The `-i` flag keeps stdin open, which the stdio transport requires; without it the server exits immediately. The user running Hermes must be in the `docker` group.

### Trade-offs

- **Gained.** No host Node.js, no host `npm install`. Databases are addressed by service name on the internal network, so you can delete the `5432:5432` mapping and stop exposing Postgres.
- **Lost.** Some debuggability — an MCP crash surfaces as a generic `docker exec` failure. You also couple Hermes to the Docker socket.
- The table-state synchronisation caveat is unchanged. Each `docker exec` is a fresh process with its own in-memory map, so MQTT remains essential.

> **Recommendation.** For a demo or evaluation box, prefer the host-Node approach in Step 5 — it is easier to troubleshoot. Choose this variant when host installs are off the table or you need Postgres unexposed.

---



## 7. Troubleshooting


| Symptom                                                             | Cause and fix                                                                                                                                                                                           |
| ------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Agent tab indicator is red                                          | Gateway API not on :3001, or wrong host bind. Step 7: `API_SERVER_HOST=127.0.0.1`, `hermes gateway restart`, then `curl http://127.0.0.1:3001/health`. Recreate backend after `.env` changes (Step 8). |
| Chat returns 401                                                    | `API_SERVER_KEY` and `HERMES_API_KEY` differ. Make them identical and restart Hermes and `docker compose up -d backend`.                                                                      |
| `tableService.connected` is false; logs show `EAI_AGAIN mqtt`       | Old bridge-network configuration. Rebuild/recreate the demo; the backend now reaches `mqtt://127.0.0.1:1884` using host networking. |
| Browser cannot reach `http://<LAN-IP>:8088/`                     | Expected: the UI is loopback-only. Open **http://localhost:8088/** on the demo machine. |
| Frontend keeps restarting; logs: `host not found in upstream "backend"` | Rebuild frontend from the current template, which proxies `/api/` to `127.0.0.1:3000` with host networking. |
| Agent replies but never calls a tool                                | MCP servers not registered or failing to start. Run the Step 5 smoke test, then `hermes doctor`. Small or heavily quantized models also simply skip tool use — try a larger one.                        |
| Agent says all tables are clean when the simulator shows dirty ones | MQTT is down, so the backend and the MCP table server have diverged. Verify `tableService.connected` is true; restart the `mqtt` container if not.                                                      |
| POS page empty; `curl localhost:3000/api/products` returns 500; backend logs `connection timeout` to Postgres | Check that the backend uses host networking and `DB_HOST=127.0.0.1`, and Postgres publishes `127.0.0.1:5432`. Confirm data: `docker compose exec postgres psql -U demo -d pos_grocery -c 'SELECT COUNT(*) FROM products;'`. |
| Sales queries return zeros                                          | No transactions exist yet. Complete Step 10.                                                                                                                                                            |
| Agent gets SQL errors about missing columns                         | A known defect: the schema tool always returns the grocery schema, so a café agent may write SQL against columns such as `order_type` that it cannot see. Harmless but visible in demos. See Section 8. |
| Config tab MCP toggles show Running but nothing works               | Those toggles are cosmetic — see Section 8. Steps 5 to 8 are the real wiring.                                                                                                                           |
| Frontend build fails during `docker compose up`                     | Lock files are gitignored and the CLI version is mismatched, so fresh installs can resolve inconsistently. Retry the build; if it persists, pin `@angular/cli` to `^17` in `frontend/package.json`.     |
| `docker compose up --build` fails on `apk` or `npm` (Podman)        | External `docker-compose` often blocks network during image build. Use plain `docker build` for each service (Step 4 Podman path), then `docker compose up -d`.                                           |
| Every build/run fails: `sd-bus call: Permission denied` / `did not get container create message from subprocess: EOF` | No systemd user session for rootless Podman. Install `libpam-systemd`, `loginctl enable-linger "$USER"`, restart `user@$(id -u).service`, and `export XDG_RUNTIME_DIR=/run/user/$(id -u)`. See the callout at the top of Step 4 Path A. |
| `podman`/`docker` says the socket or runtime dir is missing in a new shell | `XDG_RUNTIME_DIR` is unset in non-login shells. Run `export XDG_RUNTIME_DIR=/run/user/$(id -u)`, or start a fresh SSH login (sets it automatically once `libpam-systemd` is installed).            |
| `docker compose up -d` rebuilds or can't find the images you built | Build-only services (`backend`, `frontend`) have no `image:` key, so podman-compose uses a different derived name. Add `image: edgemart-backend` / `image: edgemart-frontend` to those services (Step 4). |
| `docker compose ps` shows backend **(unhealthy)** but the app works | podman-compose mangles the `wget` healthcheck quoting, so the check never runs correctly. Cosmetic — confirm with `curl localhost:3000/api/health` returning `{"status":"ok"}`. `--requires` does not gate on health anyway. |
| `docker compose up -d <svc>` errors `container name … already in use` | podman-compose can't recreate an existing container; it falls back to `podman start` (a no-op if already running). To actually pick up a config change, use `docker restart pos-backend` (or `docker rm -f` then `up -d`). |
| Compose cannot find `edgemart-qmmd:latest`                          | Run `./qmmd/build-image.sh`, or comment out the `qmmd:` service if you do not need GPU metrics.                                                                                                         |
| Frontend container will not start: bind port 80                     | Rootless Podman cannot bind host ports < 1024. Default is **8088**; do not set `FRONTEND_HOST_PORT=80` unless rootful or sysctl allows it. |
| Port already in use                                                 | Set `FRONTEND_HOST_PORT` to a free port, for example `8188`, and update backend/MCP `SNAPSHOT_BASE_URL` to match. For PostgreSQL/MQTT mappings, retain the explicit `127.0.0.1` host address. |
| Config resets after a rebuild                                       | Settings persist to a file inside the backend container with no volume behind it. Expected; re-apply from the Config tab.                                                                               |




### Useful commands

**Podman — rebuild after code changes (typical workflow):**

```bash
cd /opt/edgemart
docker build -t edgemart-backend ./backend      # after backend changes
docker build -t edgemart-frontend ./frontend    # after frontend changes
./qmmd/build-image.sh                           # after qmmd/Dockerfile changes
docker compose up -d                            # no --build
```

**Docker Engine — rebuild via compose:**

```bash
docker compose up --build -d
./qmmd/build-image.sh                           # qmmd still separate
```

**Operations:**

```bash
docker compose logs -f backend        # API errors, DB connection problems
docker compose logs -f postgres       # schema load failures on first boot
docker compose ps                     # health status of every service
hermes doctor                         # diagnose Hermes and its MCP servers
hermes gateway status                 # gateway health

docker compose down                   # stop, keep data
docker compose down -v                # stop and wipe volumes: full DB reset
```

---



## 8. Known Issues

Behaviours in the current codebase worth knowing before you demonstrate it. None block deployment; the first two are the ones people notice.

### Table state can silently diverge

The table-tracking service is a per-process singleton, and the MCP table server runs as its own process with its own copy. They converge only by republishing through MQTT. With the broker offline — a documented, supported mode — the simulator's events reach only the backend, and the agent's tool calls return stale all-clean state. It produces confident wrong answers rather than an error, so always confirm `tableService.connected` before a demo.

### The Config tab's MCP toggles do nothing useful

They spawn MCP processes with piped stdio that nothing ever reads or writes. The process idles and the UI displays a PID, but no client is attached. Hermes spawns its own copies from its config, which is the path that works. Treat the toggles as decorative.

### The schema tool ignores which database is in use

`get_schema` reads a hard-coded file identical to the grocery schema. An agent on the café database therefore sees no `order_type` column and may write ad-hoc SQL that fails. A small fix in `mcp-server.js` if it bothers you.

### Ad-hoc SQL is only lightly sandboxed

The `run_query` tool checks that a statement starts with SELECT and blocks a few chained keywords. There is no read-only role, statement timeout, or row cap before truncation, so an expensive query can tie up a connection. Acceptable on a trusted single-user box; tighten it with a read-only Postgres role and `statement_timeout` before exposing it more widely.

### Smaller items

- Settings persist inside the backend container with no volume, so they reset on rebuild.
- The GPU metrics poller starts on import and runs every second whether or not anything is watching.
- Conversation IDs are never read back from Hermes, so the full chat history is resent each turn. Long conversations grow the prompt and can approach the context limit.
- Front-end lock files are gitignored and the Angular CLI version does not match the framework version, so builds are not fully reproducible.
- Some models leak a raw tool-call marker into the chat stream (e.g. `<｜DSML｜function_calls`) when they emit provider-specific tool markup that Hermes doesn't fully strip from the content channel. The tool call still executes and returns real data; the stray token is cosmetic, but visible in demos.

---

*Revision: November 2026. Loopback-only host access, host networking for backend/frontend, and explicit local-only gateway configuration.*