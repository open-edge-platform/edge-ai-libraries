# EdgeMart

A complete Point-of-Sale system with dual experiences (**Grocery** and **Café**), 3D floor simulators, an MCP server for agentic LLM integration, and an **Agent Chat** powered by [Hermes Gateway](https://github.com/nousresearch/hermes-agent) with real-time table tracking via MQTT.

> [!WARNING]
> **DEMO ONLY — NOT FOR PRODUCTION USE.** EdgeMart is a simulated POS demonstration, not a
> production-ready retail, payment, or AI system. Do not connect it to live business or payment
> systems or use real customer, payment, or other sensitive data or credentials. Run it in an
> isolated test environment with synthetic data, keep its UI and APIs off public networks, and
> review and verify agent-generated responses and actions.

## Experiences

Switch between experiences from the toolbar toggle. Each experience has its own database, products, simulation model, and visual layout.

| Feature | Grocery | Café |
| ------- | ------- | ---- |
| Layout | 60×50 supermarket (produce, bakery, dairy, meat, aisles, 4 checkout lanes) | 30×30 café (L-shaped counter, espresso bar, pastry case, seating, window bar) |
| Customer flow | Wander → shop aisles → checkout → leave | Enter → queue → order → wait for drink → sit (dine-in) or leave (takeout) |
| Customer types | Shoppers | 60% takeout (orange) / 40% dine-in (purple) |
| Products | 20 grocery items across 8 categories | 32 items: espresso, coffee, tea, cold drinks, bagels, donuts, pastries, cakes |
| Customer range | 3–100 | 3–30 |
| Staff | — | Baristas (behind counter) + Floor staff (1:10 ratio, clears dirty tables) |

## Components

### Frontend (Angular POS)
- Angular framework with Material Design
- Dark/Standard theme switching
- Experience switcher (Grocery / Café)
- Integrated simulator snap-on option
- Configuration page for MCP server management
- **Agent Chat** tab for agentic AI interaction

### Backend (RESTful API)
- Node.js + Express
- Dual PostgreSQL databases (one per experience)
- Experience-aware routing via `X-Experience` header
- Product and transaction management
- **MQTT Table-Status Service** — real-time table state tracking
- **Chat Route** — proxies to Hermes Gateway with SSE streaming

### Simulator (WebGL 3D Floor)
- Angular + Three.js (WebGL)
- Experience-specific scene (grocery or café)
- Configurable customer count and simulation speed (0.25x–5x)
- Interactive: orbit camera, click to select fixtures, move/rotate/scale (G/R/S keys)
- Zone labels and dollar sign effect on transactions
- **Simulated vision events** — emits table state changes (occupied/dirty/cleared) to backend

### MCP Servers (Model Context Protocol)
- **pos-tools** — 11 tools for querying products, sales, customers, and schema
- **table-status** — 9 tools for real-time table monitoring via MQTT vision events
- Toggle on/off from the Config UI or run standalone

### Agent Chat (Hermes + MCP)
- Chat UI with streaming responses
- Sidebar showing connection status, available tools, and live table grid
- Hermes Gateway connects to multiple MCP servers (POS, table-status, external vision AI)
- Simulator generates synthetic vision events when external hardware is unavailable

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│  Frontend (Angular)                                              │
│  POS │ Transactions │ Simulator │ Agent Chat │ Config            │
└──────────────────────────────────────────────────┬──────────────┘
                                                   │ HTTP/SSE
┌──────────────────────────────────────────────────┼──────────────┐
│  Backend (Express)                               │              │
│  REST API │ MQTT Service │ Chat Proxy ───────────┘              │
│                │                                                 │
│  MCP Servers: pos-tools │ table-status                          │
└────────────────┼────────────────────────────────────────────────┘
                 │ MQTT                    │ stdio
┌────────────────┼────────┐    ┌──────────┴──────────┐
│  MQTT Broker             │    │  Hermes Gateway      │
│  (Mosquitto)             │    │  (LLM + MCP client)  │
└────────────────┬─────────┘    └──────────────────────┘
                 │
┌────────────────┴─────────┐
│  Vision AI System         │
│  (or Simulator fallback)  │
└───────────────────────────┘
```

## Quick Start

### Prerequisites
- Node.js 18+
- PostgreSQL 14+
- Angular CLI (`npm install -g @angular/cli`)
- MQTT Broker (optional, for table tracking — see below)
- Hermes Gateway (optional, for agent chat — see below)

### Database Setup
```bash
# Grocery database
createdb -U demo pos_grocery
psql -U demo -d pos_grocery -f database/grocery/schema.sql

# Café database
createdb -U demo pos_cafe
psql -U demo -d pos_cafe -f database/cafe/schema.sql
```

### Backend
```bash
cd backend
npm install
cp .env.example .env  # Set DB_PASSWORD and HERMES_API_KEY before starting
npm run dev
```

### Frontend (includes Simulator)
```bash
cd frontend
npm install
ng serve
```

Navigate to `http://localhost:4200`

---

## MQTT Broker Setup

The table-status service subscribes to MQTT topics to receive vision events. Any MQTT v3.1.1/v5 broker works. [Eclipse Mosquitto](https://mosquitto.org/) is recommended.

### Install Mosquitto

**Windows (winget):**
```bash
winget install EclipseMosquitto.Mosquitto
```

**macOS:**
```bash
brew install mosquitto
brew services start mosquitto
```

**Linux (apt):**
```bash
sudo apt install -y mosquitto mosquitto-clients
sudo systemctl enable --now mosquitto
```

**Docker:**
```bash
docker run -d --name mosquitto -p 127.0.0.1:1883:1883 eclipse-mosquitto:2
```

### Verify
```bash
# In one terminal, subscribe:
mosquitto_sub -t "cafe/vision/events"

# In another, publish a test event:
mosquitto_pub -t "cafe/vision/events" -m '{"tableId":"table-3","event":"dirty","source":"test","timestamp":"2026-01-01T00:00:00Z"}'
```

### Configure in Backend
Add to `backend/.env`:
```env
MQTT_BROKER_URL=mqtt://localhost:1883
CAFE_TABLE_COUNT=15
```

### MQTT Topics

| Topic | Publisher | Description |
|-------|----------|-------------|
| `cafe/vision/events` | Vision AI / Simulator | Table state detections (occupied, dirty) |
| `cafe/pos/events` | POS Backend | Internal state changes |
| `cafe/staff/events` | Staff App | Manual table clearing |

### Event Payload Format
```json
{
  "tableId": "table-4",
  "event": "occupied|dirty|cleared",
  "timestamp": "2026-05-19T10:30:00Z",
  "source": "camera-2|simulator-vision|staff-app",
  "metadata": {}
}
```

> **Note:** When no MQTT broker is available, the table-status service runs in offline mode. The café simulator still sends events directly via HTTP to `/api/chat/tables/event`.

---

## Hermes Agent Setup

The Agent Chat tab communicates with [Hermes Agent](https://github.com/nousresearch/hermes-agent) (v0.14+), an autonomous AI agent by Nous Research that connects to MCP servers and runs an LLM reasoning loop. It exposes a gateway API that the backend proxies to.

📖 [Full Hermes documentation →](https://hermes-agent.nousresearch.com/docs/)

### Install Hermes Agent

**Linux / macOS / WSL2:**
```bash
curl -fsSL https://raw.githubusercontent.com/NousResearch/hermes-agent/main/scripts/install.sh | bash
source ~/.bashrc
```

**Windows (native PowerShell — early beta):**
```powershell
iex (irm https://raw.githubusercontent.com/NousResearch/hermes-agent/main/scripts/install.ps1)
```

**Via pip:**
```bash
pip install hermes-agent
hermes postinstall
```

### Choose a Model Provider

Run the interactive model selector:
```bash
hermes model
```

Select **"Custom Endpoint"** for local models (LM Studio, Ollama, vLLM, etc.) or choose a hosted provider (OpenRouter, Anthropic, OpenAI, Nous Portal, etc.).

> **Important:** Hermes requires a model with at least **64K tokens of context**. If using a local model, set context length to at least 65536.

### Configure MCP Servers

Add the EdgeMart MCP servers to `~/.hermes/config.yaml`:

```yaml
mcp_servers:
  edgemart-pos:
    command: node
    args:
      - /path/to/pos-simulator/backend/src/mcp-server.js
    env:
      DB_HOST: localhost
      DB_PORT: "5432"
      MCP_DB_NAME: pos_cafe
      DB_USER: demo
      DB_PASSWORD: "<YOUR_DATABASE_PASSWORD>"

  edgemart-table-status:
    command: node
    args:
      - /path/to/pos-simulator/backend/src/mcp-table-status.js
    env:
      MQTT_BROKER_URL: mqtt://localhost:1883
      CAFE_TABLE_COUNT: "15"
```

Replace `/path/to/pos-simulator` with your actual project path.

Or set via CLI:
```bash
hermes config set mcp_servers.edgemart-pos.command node
hermes config set mcp_servers.edgemart-pos.args '["/path/to/pos-simulator/backend/src/mcp-server.js"]'
```

### Enable the API Server

The gateway includes an **API Server** that exposes Hermes as an OpenAI-compatible HTTP endpoint with full tool access. This is what the POS backend connects to.

Add to `~/.hermes/.env`:
```env
API_SERVER_ENABLED=true
API_SERVER_PORT=3001
API_SERVER_HOST=127.0.0.1
API_SERVER_KEY=<YOUR_HERMES_API_KEY>
```

> **Local access only:** Keep `API_SERVER_HOST=127.0.0.1`. The Linux Compose
> backend uses host networking to reach this loopback-only gateway.

Replace `<YOUR_HERMES_API_KEY>` with an operator-provided strong key of at least
16 characters accepted by Hermes. EdgeMart does not generate a key or supply a
fallback. The backend only passes this key to the third-party Hermes gateway.

### Start the Gateway

The API server runs as part of the gateway process:

```bash
# In the foreground (recommended for WSL/Docker/Termux):
hermes gateway run

# As a systemd/launchd service (Linux/macOS):
hermes gateway start
```

You should see:
```
[API Server] API server listening on http://127.0.0.1:3001
```

> **WSL users:** Use `hermes gateway run` — WSL's systemd support is unreliable.
> Wrap in tmux for persistence: `tmux new -s hermes 'hermes gateway run'`

### Using OpenVINO Model Serving (OVMS) as the Local LLM

**1. Follow the README in this [repo](https://github.com/wallacezq/ovms-ptl) to setup model server. 

**2. Configure Hermes to use LM Studio:**

```bash
hermes model
# Select: "Custom Endpoint"
# Base URL: http://localhost:1234/v1
# API Key: lm-studio  (any non-empty string)
# Model: hermes-3-llama-3.1-8b  (as shown in LM Studio)
```

Or set manually in `~/.hermes/config.yaml`:
```yaml
model: Qwen/Qwen3-8B
provider: lmstudio
base_url: http://localhost:8000/v3
```

**3. Verify OVMS is serving:**
```bash
curl http://localhost:8000/v3/models
# Should list the loaded model
```

**4. Start the gateway (API server starts automatically):**
```bash
hermes gateway run
```

> **Tips for local models:**
> - Use at least Q4_K_M quantization for reliable function calling
> - Models with native tool-use training (DeepSeek, Qwen, etc) work best
> - Ensure enough VRAM for model + 32K context
> - If tool calls fail, try a larger model or higher quantization

### Configure Backend Connection

Add to `backend/.env`:
```env
HERMES_GATEWAY_URL=http://localhost:3001
HERMES_API_KEY=<YOUR_HERMES_API_KEY>
```

The backend proxies to the API server's OpenAI-compatible endpoints:
- `POST /v1/chat/completions` — streaming chat with tool use
- `GET /health` — health check
- `GET /v1/models` — list available models

### Verify

```bash
hermes doctor          # Check overall health
hermes gateway status  # Check gateway is running

# Test the API server directly:
curl http://localhost:3001/health
# → {"status":"ok"}

curl http://localhost:3001/v1/models \
  -H "Authorization: Bearer $HERMES_API_KEY"
# → lists "hermes-agent" model
```

### Quick Reference

| Command | Purpose |
|---------|---------|
| `hermes setup` | Full setup wizard |
| `hermes model` | Choose/switch LLM provider |
| `hermes mcp add` | Add an MCP server |
| `hermes tools` | Configure enabled tools |
| `hermes gateway run` | Start gateway + API server in foreground |
| `hermes gateway start` | Start as background service (systemd/launchd) |
| `hermes gateway status` | Check gateway health |
| `hermes doctor` | Diagnose issues |
| `hermes update` | Update to latest version |

Once running, the **Agent** tab in the frontend will show a green connection indicator and you can chat with the agent.

---

## MCP Server (POS Tools)

The MCP server exposes POS data to agentic LLMs via the Model Context Protocol. It follows the experience the UI is on: before each tool call it asks the backend (`GET /api/experience`, `EDGEMART_API_URL`) whether the Grocery or Café tab is active and queries `GROCERY_DB_NAME` or `CAFE_DB_NAME` accordingly. If the backend is unreachable it falls back to `MCP_DB_NAME` (grocery by default).

### Running Standalone
```bash
cd backend
npm run mcp                           # follows the UI toggle; grocery DB when the backend is down
MCP_DB_NAME=pos_cafe npm run mcp      # café DB as the offline fallback
```

### POS Tools

| Tool                     | Description                                              |
| ------------------------ | -------------------------------------------------------- |
| `list_categories`        | List all product categories                              |
| `search_products`        | Search products by name or category                      |
| `get_product_details`    | Get details for a specific product                       |
| `get_sales_summary`      | Revenue summary with top products and category breakdown |
| `get_sales_by_date`      | Daily sales totals for trend analysis                    |
| `get_product_sales`      | Full sales history for a product                         |
| `list_customers`         | List customers, optionally loyalty-only                  |
| `get_customer_purchases` | Purchase history for a customer                          |
| `get_top_customers`      | Top customers by spending                                |
| `run_query`              | Run ad-hoc read-only SQL queries                         |
| `get_schema`             | View the database schema                                 |

## MCP Server (Table Status)

Exposes real-time table tracking to the Hermes agent.

### Running Standalone
```bash
cd backend
npm run mcp:tables
```

### Table Status Tools

| Tool                  | Description                                        |
| --------------------- | -------------------------------------------------- |
| `get_all_tables`      | Current status of all café tables                  |
| `get_dirty_tables`    | List tables needing cleaning                       |
| `get_occupied_tables` | List tables currently in use                       |
| `get_clean_tables`    | List available tables                              |
| `get_table_history`   | State change timeline for a specific table         |
| `get_table_stats`     | Aggregate stats (avg dirty duration, busiest, etc) |
| `mark_table_cleared`  | Mark a table as cleared by staff                   |
| `mark_table_occupied` | Mark a table as occupied                           |
| `get_service_status`  | MQTT connection and service health                 |

### Client Configuration

Add to your MCP client config (e.g. Claude Desktop `claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "edgemart-grocery": {
      "command": "node",
      "args": ["<path-to>/backend/src/mcp-server.js"]
    },
    "edgemart-table-status": {
      "command": "node",
      "args": ["<path-to>/backend/src/mcp-table-status.js"]
    }
  }
}
```

---

## Simulated Vision Events

When the external vision AI system is not available, the **café simulator** generates synthetic vision events:

| Simulator Event | MQTT Equivalent | Timing |
|----------------|-----------------|--------|
| Customer sits at table | `occupied` | Immediate |
| Customer leaves table | `dirty` | 1–4s delay (simulates CV processing) |
| Staff clears table | `cleared` | Immediate |

These events are POSTed to `POST /api/chat/tables/event` and feed into the TableStatusService, exercising the full pipeline without hardware.

---

## Docker Deployment

Run the entire stack (frontend, backend, PostgreSQL, MQTT, GPU metrics) in containers with a single command.

### Prerequisites
- Linux: the backend and frontend use host networking with explicit loopback listeners
- Docker Engine 24+ and Docker Compose v2

### Start All Services

```bash
docker compose up --build
```

### Services

| Service | Container | Port | Description |
|---------|-----------|------|-------------|
| `frontend` | pos-frontend | **8088** | HTTP Angular UI + nginx reverse proxy (host networking, loopback listener) |
| `backend` | pos-backend | 3000 | Express API + metrics SSE |
| `postgres` | pos-postgres | 5432 | Dual databases (pos_grocery, pos_cafe) |
| `mqtt` | pos-mqtt | 1884, 9001 | MQTT broker (TCP + WebSocket) |
| `qmmd` | pos-qmmd | 9101 | Intel GPU metrics (Prometheus endpoint) |

Open http://localhost:8088 after startup.

### Loopback-only networking

The demo is for local use on the machine that owns it. Backend and frontend
containers share the Linux host's network namespace and explicitly listen on
`127.0.0.1:3000` and `127.0.0.1:8088`. This lets them reach the host's
loopback-only Hermes gateway, inference server, PostgreSQL and MQTT ports
without exposing those services to the LAN. Host networking removes network
namespace isolation for backend/frontend; it is not an additional sandbox.
PostgreSQL and MQTT retain container networking, with published ports bound
only to `127.0.0.1`. MQTT uses host port **1884** by default (container port
1883); setting `MQTT_HOST_PORT=1883` still binds only to loopback.

The inference launchers publish vLLM, OVMS and llama.cpp ports only on
`127.0.0.1`; an inference process listening on `0.0.0.0` inside its separate
container namespace is not a host-wide listener.

The installer does not launch a voice gateway. The backend's optional voice
target defaults to `http://127.0.0.1:8095`; if you install that service
separately, configure its own listener to bind to `127.0.0.1`.

After updating an existing install, run from the repository root:
```bash
REBUILD_DEMO=Y ./install.sh demo up
```
This recreates inference and demo containers and updates/restarts Hermes when
its bind setting changes, while preserving database and MQTT volumes. Old
`host.docker.internal` URLs in the demo `.env` are migrated to `127.0.0.1`.
Standalone `./deploy.sh up` updates the demo and Hermes but does not recreate
the inference container.

Verify on the demo host:
```bash
sudo ss -ltnp | grep -E ':(3001|8095|8088|3000|5432|1883|1884|9001|8000)\b'
docker ps --format 'table {{.Names}}\t{{.Ports}}'
curl --noproxy '*' http://127.0.0.1:3000/api/health
curl --noproxy '*' http://127.0.0.1:8088/api/products
```
Host listeners must show `127.0.0.1`, not `0.0.0.0`, `*` or `[::]`.
Host-networked backend/frontend have no published-port mapping in `docker ps`;
use `ss` to check their actual listeners. An uninstalled voice service has no
listener. Requests to these ports through the host's LAN IP must fail, including
from another machine; check that explicitly after migration. Use the local
browser at `http://localhost:8088`, not a LAN-IP URL.

### Docker Compose Environment

Configure via `.env` in `06-demo-retailer` (or export variables). Replace the
placeholders before starting; both credentials are required:

```env
DB_PASSWORD=<YOUR_DATABASE_PASSWORD>
CAFE_TABLE_COUNT=15
HERMES_API_KEY=<YOUR_HERMES_API_KEY>
```

The PostgreSQL username is `demo`; `DB_PASSWORD` has no default and must be
provided by the operator. Choose a unique, strong password. Compose and the
installer store it as unencrypted text in `06-demo-retailer/.env` and pass it
to the containers as an environment variable. The file is Git-ignored, but
protect it from other users on the host (for example, `chmod 600 .env`) and
never commit or share it. This protects the credential from being hard-coded
in the repository; it does not make the demo a production-secure deployment.

### Rebuild After Code Changes

```bash
docker compose up --build backend frontend
```

### Stop and Clean Up

```bash
docker compose down           # Stop containers (keeps data volumes)
docker compose down -v        # Stop and remove data volumes (full reset)
```

### Repeat runs on the same machine

Stack lifecycle is managed by **[`deploy.sh`](deploy.sh)** (same CLI idea as `02-local-inferencing/deploy.sh`):

```bash
cd 06-demo-retailer
./deploy.sh up              # prep .env + register MCP + reload gateway, then reuse/rebuild the stack
REBUILD_DEMO=Y ./deploy.sh up   # force rebuild + recreate after code changes or git pull
./deploy.sh mcp            # (re)register EdgeMart MCP tools + reload the gateway only
./deploy.sh gateway status # up | stop | status for the Hermes gateway
```

`deploy.sh` is the single source of truth for EdgeMart-specific setup: it prepares
`.env` (required DB password and operator-provided Hermes API key sync), registers the EdgeMart MCP tools with
the Hermes gateway, and reloads the gateway — all as the invoking (rootless) user.
From the repo root, `./install.sh demo up` (or the full bootstrap) runs the
host/agent (Hermes model + inference) orchestration and then delegates to
`./deploy.sh up` via `as_real_user`, so both entry points share one implementation.
Standalone `./deploy.sh up`/`mcp` assume Hermes is already installed.

Before setup, supply `API_SERVER_KEY` in `~/.hermes/.env` and `DB_PASSWORD` in
`06-demo-retailer/.env` (or export `DB_PASSWORD`). Deployment fails explicitly
if either is missing; it never generates or seeds credentials.

This demo does not provide production-grade security. In addition to storing
the database password in plaintext in `.env`, its Mosquitto broker allows
anonymous connections and uses unencrypted MQTT/WebSocket listeners; local
inference endpoints also do not require authentication. Do not expose these
services to an untrusted network.

The demo serves plain HTTP and does not generate TLS certificates. Keep it and
its services inside the local host trust boundary: HTTP does not encrypt traffic,
including the backend's required bearer token to Hermes. Microphone recording works through
`http://localhost:8088` on the demo host, but browsers generally block microphone
access through a LAN-IP HTTP URL. Local inference endpoints must accept requests
without authentication; optional vision API-key support has been removed.

For an existing installation, rebuild with `REBUILD_DEMO=Y ./deploy.sh up` to
replace the TLS-enabled frontend, and change any explicit `SNAPSHOT_BASE_URL`
override in `.env` or the Hermes table-status MCP configuration to `http://`.
Remove obsolete `FRONTEND_TLS_SAN` and `VISION_API_KEY` settings. Existing
PostgreSQL volumes retain their password: use that password, or rotate it in
PostgreSQL before updating the backend and MCP settings. Editing `.env` alone
does not change an initialized database password.

- If the stack is already **healthy**, `./deploy.sh up` reuses running containers — no rebuild.
- After local changes or **`git pull`**, set **`REBUILD_DEMO=Y`** (or **`INSTALL_DEMO_REBUILD=1`**) so images rebuild and containers recreate even when health checks pass.
- When a rebuild runs, `edgemart-backend` / `edgemart-frontend` tags move to new image IDs and old layers become **dangling** (`<none>`). By default, dangling images are pruned after rebuild. Set `INSTALL_DEMO_PRUNE_DANGLING=0` to keep them.
- Tagged images (`postgres:16-alpine`, `eclipse-mosquitto:2`) and data volumes are **never** removed automatically. A full reset still requires `docker compose down -v` or `./deploy.sh down -v`.

### Database Initialization

On first run, PostgreSQL automatically:
1. Creates `pos_grocery` and `pos_cafe` databases
2. Runs the schema + seed data from `database/grocery/schema.sql` and `database/cafe/schema.sql`

Existing volumes initialized with the old `postgres` username are not changed
by Compose. PostgreSQL will not rename the role used by the current session, so
use a temporary superuser connection to rename it:
```bash
docker compose exec postgres psql -U postgres -d postgres -c 'CREATE ROLE edgemart_migrate WITH LOGIN SUPERUSER;'
docker compose exec postgres psql -U edgemart_migrate -d postgres -c 'ALTER ROLE postgres RENAME TO demo;'
docker compose exec postgres psql -U demo -d postgres -c 'DROP ROLE edgemart_migrate;'
```
These commands use the container's local PostgreSQL connection. If the rename
fails, keep the temporary role until the migration is resolved; after the rename
succeeds, remove it with the final command.

To re-initialize, remove the postgres volume:
```bash
docker compose down -v
docker compose up --build
```

### Connecting Hermes Agent to Dockerized Services

If running Hermes outside Docker, point it at the exposed ports:

```yaml
# ~/.hermes/config.yaml
mcp_servers:
  edgemart-pos:
    command: node
    args: ["/path/to/pos-simulator/backend/src/mcp-server.js"]
    env:
      DB_HOST: localhost
      DB_PORT: "5432"
      DB_PASSWORD: "<YOUR_DATABASE_PASSWORD>"
      MCP_DB_NAME: pos_cafe

  edgemart-table-status:
    command: node
    args: ["/path/to/pos-simulator/backend/src/mcp-table-status.js"]
    env:
      MQTT_BROKER_URL: "mqtt://localhost:1883"
      CAFE_TABLE_COUNT: "15"
```

### GPU Metrics in Docker

The `qmmd` container runs [qmmd](https://github.com/ulissesf/qmassa) (Prometheus daemon from the qmassa project) with `privileged: true`, host PID namespace, and host networking. It exposes Intel GPU metrics on port 9101 which the backend scrapes every second.

The backend's `/api/metrics/stream` SSE endpoint collects:
- **CPU/Memory** — natively via Node.js `os` module
- **GPU** — scraped from qmmd at `http://127.0.0.1:9101/metrics`
- **NPU** — read from sysfs when available

---

## GPU Metrics (qmmd)

The system metrics panel uses [qmmd](https://github.com/ulissesf/qmassa) (a Prometheus daemon from the qmassa project) to read Intel GPU engine utilization, frequency, power, and temperature.

In Docker, qmmd runs as a dedicated container with host networking and PID namespace. For local development you can run it manually.

### Install qmmd (Manual / Non-Docker)

**From crates.io (requires Rust toolchain):**
```bash
# Install Rust if not already present
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh
source ~/.cargo/env

# Install qmmd
cargo install qmmd
```

**Run:**
```bash
sudo qmmd -f -p 9101 -m 1000
# -f = use DRM fdinfo (no perf PMU needed)
# -p = port
# -m = update interval in ms
```

**Verify:**
```bash
curl http://localhost:9101/metrics
```

### Requirements

- Linux with Intel GPU (i915 or xe driver)
- Root access (or appropriate capabilities)
- Access to `/dev/dri/`, `/sys/`, and `/proc/`

### Exposed Metrics

| Metric | Description |
|--------|-------------|
| `qmmd_gpu_engine_utilization_ratio` | Per-engine utilization (render, compute, video, copy, video-enhance) |
| `qmmd_gpu_actual_frequency_hertz` | Current GPU frequency |
| `qmmd_gpu_power_watts` | GPU and package power draw |
| `qmmd_gpu_temperature_celsius` | Package temperature |

> **Note:** If qmmd is not reachable, the metrics panel gracefully hides the GPU section — all other metrics (CPU, NPU, memory) continue to work.

---

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `DB_HOST` | `localhost` | PostgreSQL host |
| `DB_PORT` | `5432` | PostgreSQL port |
| `DB_USER` | `demo` | PostgreSQL user |
| `DB_PASSWORD` | — | Operator-supplied PostgreSQL password for user `demo`; stored as plaintext in `.env` |
| `GROCERY_DB_NAME` | `pos_grocery` | Grocery database name |
| `CAFE_DB_NAME` | `pos_cafe` | Café database name |
| `MCP_DB_NAME` | (uses GROCERY_DB_NAME) | MCP server target DB |
| `MQTT_BROKER_URL` | `mqtt://localhost:1883` | MQTT broker connection string; demo broker allows anonymous, unencrypted connections |
| `CAFE_TABLE_COUNT` | `15` | Number of tracked tables (9 floor + 6 bar) |
| `HERMES_GATEWAY_URL` | `http://localhost:3001` | Hermes agent gateway URL |
| `QMMD_URL` | `http://qmmd:9101` | qmmd GPU metrics endpoint |
| `PORT` | `3000` | Backend API port |

Or toggle the MCP server from the **Config** tab in the UI.
