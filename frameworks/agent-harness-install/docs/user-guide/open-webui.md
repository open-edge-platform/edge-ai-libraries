# Open WebUI

Open WebUI is an optional chat front end for the model AHI serves. It is off by
default. It runs as one Docker container next to the Inference Router. The Router
connection sends every request to the Router, the same endpoint the agents use, so
Router telemetry and routing apply to it as well. It has three modes:

| Mode | What Open WebUI offers | Where it works |
|---|---|---|
| `agent` (default) | The Hermes agent (`hermes-agent`) only | Host runtime, Open WebUI on `127.0.0.1`, Hermes installed |
| `both` | The Router models and the Hermes agent | Same as `agent` |
| `router` | The Router models only | Any runtime and bind address |

## Enable and disable

```bash
./install.sh --model <model> --with-webui[=router|agent|both]   # install, plus Open WebUI (bare flag = agent)
./install.sh webui enable [router|agent|both]                   # add it to an existing deployment (needs the Router)
./install.sh webui show                                         # URL and admin email
./install.sh webui disable [--delete-data]                      # remove the container; keep or delete the chat data
```

`--with-webui` and `webui enable` record the choice and the mode, so every later
`./install.sh` run re-applies Open WebUI (and recreates it when a setting below
changed). `webui disable` records the opposite. Export your
[credentials](#credentials-you-provide) first.

Open WebUI is published on port `3000` of the same address as the Router
(loopback unless `HARNESS_BIND_HOST` or the advertised host says otherwise). With
`--runtime openshell` it must stay on `127.0.0.1`, and only `router` mode works
(`--with-webui=router`).

## Host and OpenShell modes

Open WebUI is a Docker container, so it is deployed the same way in host mode
and in `--runtime openshell`; it does not depend on where the agent runs.

- Open WebUI reaches the Router by container name over the private backend
  network.
- A host-mode agent is a process on the host and uses the Router's published
  port, `127.0.0.1:<HARNESS_IR_PORT>`. An OpenShell sandbox uses the same
  published port as `host.openshell.internal:<HARNESS_IR_PORT>`. Neither joins
  the backend network, and the default sandbox policy opens only the Router
  endpoint, so an agent cannot reach Open WebUI.
- Every client goes through the same Router, so its telemetry covers chat and
  agents alike.
- Host mode may publish the UI beyond loopback (`HARNESS_BIND_HOST` or
  `HARNESS_ADVERTISED_HOST`). OpenShell mode does not: `enable` stops unless the
  UI stays on `127.0.0.1`.

## Credentials you provide

Open WebUI needs an admin login and a session signing key. The installer has no
default for them and generates nothing: bring your own and export them before
you deploy. If one is missing, `--with-webui` and `webui enable` stop before
changing anything and list what is missing.

```bash
export HARNESS_WEBUI_ADMIN_EMAIL=admin@your-company.com
export HARNESS_WEBUI_ADMIN_PASSWORD='<a strong password of your choice>'
export HARNESS_WEBUI_SECRET_KEY="$(openssl rand -base64 32)"   # at least 32 characters
./install.sh --model <model> --with-webui
```

| Variable | Purpose |
|---|---|
| `HARNESS_WEBUI_ADMIN_EMAIL` | Login email of the admin account |
| `HARNESS_WEBUI_ADMIN_PASSWORD` | Password of the admin account |
| `HARNESS_WEBUI_SECRET_KEY` | Key that signs login sessions (the token); at least 32 characters |

Keep them safe:

- Set them in your shell or a secrets manager, not inline on the command line
  (it lands in shell history), and do not commit them.
- The installer never writes the password or the key to disk and never prints
  them. They reach the container by name, not as command-line arguments. The
  container's environment still holds them, so anyone who can run `docker inspect`
  can read them.
- They are read only when the container is created: on `--with-webui`, on
  `webui enable`, and on a later run that has to recreate the container. An
  unchanged container is reused without them.
- Keep the same secret key for as long as the deployment lives. To change it, run
  `./install.sh webui disable`, then `webui enable [router|agent|both]` with the new value (users
  must sign in again).

## Login

Sign in at the Open WebUI URL with `HARNESS_WEBUI_ADMIN_EMAIL` and
`HARNESS_WEBUI_ADMIN_PASSWORD`. Sign-up is disabled, so nobody else can register.
`webui show` prints the URL and the admin email.

Open WebUI reads the admin credentials only while its data volume has no users.
The email is recorded in `~/.agent-harness-install/webui-admin-email` when the
installer creates the data volume (it is not a secret) and used from then on. If
the state directory is lost but the volume is kept, `webui show` reports the
email as not recorded and the account keeps the credentials it was created with.
Changing the email or the
password in the environment later does not change an existing account; change
the password in Open WebUI itself. To start over with new credentials, run
`./install.sh webui disable --delete-data` (it also clears the recorded email),
export the new values and enable it again.

## Agent mode: the Hermes agent in Open WebUI

In `agent` mode (the default) Open WebUI connects to Hermes only, so a chat uses
Hermes's tools, skills and MCP servers; the model is called `hermes-agent`. In `both`
mode it also keeps the Router connection, so the Router models are listed next to
`hermes-agent` for plain chat without tools. Hermes itself still uses the Router for
inference in both modes.

```bash
./install.sh --model <model> --harness hermes --with-webui    # install with it (Hermes only)
./install.sh webui enable                                     # add it to an existing deployment
./install.sh webui enable both                                # Hermes and the Router models
./install.sh webui enable router                              # back to the Router only
```

It needs Hermes installed on the host. How it works:

- The installer writes one marked block (`API_SERVER_ENABLED`, `API_SERVER_HOST`,
  `API_SERVER_PORT`, `API_SERVER_KEY`) into Hermes's `.env`
  (`~/.hermes/.env`, or `$HERMES_HOME/.env`) and starts `hermes gateway run` in the
  background. The key is generated once, kept in that file only, and passed to Open
  WebUI by name. Everything else in `.env` is left alone; if `API_SERVER_*` is already
  set outside the block, the command stops instead of overwriting it.
- The API server listens on the private backend network's gateway address
  (port `8642`, `HARNESS_WEBUI_AGENT_PORT`), which the Open WebUI container reaches
  and the LAN does not. A host firewall that drops traffic from Docker networks
  to the host must allow that port.
- Open WebUI keeps the connections it stored on the first start, so any change of the
  connections (switching between `router`, `agent` and `both`) resets its stored connection settings once (your chats and
  accounts are kept; admin-page settings are reset like with `--reset-config`).
- `webui disable` stops the gateway this installer started and removes the managed
  block from Hermes's `.env`; `webui enable` writes the block again and starts the
  gateway (with a new key, so Open WebUI's stored connections are reset once). The installer only stops a gateway it started itself. If one you
  started is already answering when the settings change, restart it yourself with
  `hermes gateway restart`.
- Hermes must already be pointed at the Router (see the Hermes steps printed by
  `./install.sh onboard`); a fresh Hermes defaults to a hosted provider, and the installer
  warns when `model.base_url` is not the Router's URL. Its context window must be at least 64000 tokens: the
  agent's own prompt is far larger than a plain chat.

Security: every Open WebUI user who can pick `hermes-agent` runs Hermes's tools on this
host as your user: shell commands, files, MCP servers. Treat the agent connection
as access to this account.

- It is refused while Open WebUI is published beyond `127.0.0.1`, unless you set
  `HARNESS_WEBUI_AGENT_ALLOW_REMOTE=1`. Prefer an SSH tunnel. Use `router` mode
  to publish Open WebUI without the agent.
- It is refused in `--runtime openshell`: the agent there lives in a sandbox, not on
  the host. Use `--with-webui=router`.
- Consider Hermes's sandboxed terminal: `hermes config set terminal.backend docker`.
- `./uninstall.sh` stops the gateway and removes the `.env` block.

Only Hermes is supported for now.

## What is configured

| Setting | Value |
|---|---|
| Model connection | `http://agent-harness-install-ir:8000/v1` over the private backend network (Ollama is off); not in `agent` mode, which connects to Hermes only |
| Image | `ghcr.io/open-webui/open-webui:v0.14.3-slim` (no bundled embedding models) |
| Data | Docker volume `agent-harness-install-webui-data`, labelled as installer-owned |
| Background generation | Title, tag, follow-up, autocomplete and retrieval-query generation are off, so a single local model is not busy with side requests. Set `HARNESS_WEBUI_BACKGROUND_TASKS=1` to keep them. |

Open WebUI stores the connection and generation settings in its own database on
the first start, and the database wins over the environment afterwards. To
apply the installer's values again (for example after renaming
`HARNESS_IR_CONTAINER`), run `./install.sh webui enable [router|agent|both] --reset-config` once:
the reset runs on one start, then the container is replaced by one without the
flag, so later restarts keep your admin-page changes.
Settings changed in the Open WebUI admin pages are otherwise kept.

When the upstream is an external endpoint (`HARNESS_LLM_ROUTER_ENDPOINT`), the
Router is still placed on the private backend network so Open WebUI can reach it
by name.

## Environment

| Variable | Default |
|---|---|
| `HARNESS_WEBUI_ADMIN_EMAIL` | required, no default |
| `HARNESS_WEBUI_ADMIN_PASSWORD` | required, no default |
| `HARNESS_WEBUI_SECRET_KEY` | required, no default (at least 32 characters) |
| `HARNESS_WEBUI_PORT` | `3000` |
| `HARNESS_WEBUI_IMAGE` | `ghcr.io/open-webui/open-webui:v0.14.3-slim` |
| `HARNESS_WEBUI_CONTAINER` | `agent-harness-install-webui` |
| `HARNESS_WEBUI_VOLUME` | `agent-harness-install-webui-data` |
| `HARNESS_WEBUI_BACKGROUND_TASKS` | unset (background generation off) |
| `HARNESS_WEBUI_AGENT_PORT` | `8642` (Hermes API server, agent connection only) |
| `HARNESS_WEBUI_AGENT_ALLOW_REMOTE` | unset (agent connection refused when the UI is not on loopback) |

A same-named container or volume that this installer did not create is never
reused, changed or removed; the command stops and says so.

## Uninstall

`./uninstall.sh` removes the container and the data volume. Pass
`--keep-webui-data` to keep the chat history. The admin account stored in that
volume keeps the credentials it was created with.
