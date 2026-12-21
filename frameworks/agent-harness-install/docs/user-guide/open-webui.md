# Open WebUI

Open WebUI is an optional chat front end for the model AHI serves. It is off by
default. It runs as one Docker container next to the Inference Router and sends
every request to the Router, the same endpoint the agents use, so Router
telemetry and routing apply to it as well.

## Enable and disable

```bash
./install.sh --model <model> --with-webui    # install, plus Open WebUI
./install.sh webui enable                    # add it to an existing deployment (needs the Router)
./install.sh webui show [--show-password]    # URL and admin login
./install.sh webui disable [--delete-data]   # remove the container; keep or delete the chat data
```

`--with-webui` and `webui enable` record the choice, so every later
`./install.sh` run re-applies Open WebUI (and recreates it when a setting below
changed). `webui disable` records the opposite.

Open WebUI is published on port `3000` of the same address as the Router
(loopback unless `HARNESS_BIND_HOST` or the advertised host says otherwise). With
`--runtime openshell` it must stay on `127.0.0.1`.

## Login

The installer creates the admin account on the first start. Its email is
`HARNESS_WEBUI_ADMIN_EMAIL` (default `admin@example.com`); the password is
random and stored in `~/.agent-harness-install/webui-admin-password` (owner-only).
`webui show` prints the URL and email and names the password file;
`webui show --show-password` prints the password. Sign-up is disabled, so
nobody else can register.

Open WebUI reads the admin credentials only while its data volume has no users.
The email is recorded in `~/.agent-harness-install/webui-admin-email` on the first
start and used from then on, so changing `HARNESS_WEBUI_ADMIN_EMAIL` later does not
change an existing account. A reinstall with a kept volume generates a new password
that does not apply to it. To start over, run
`./install.sh webui disable --delete-data` (it also clears the stored email and
password) and enable it again.

## What is configured

| Setting | Value |
|---|---|
| Model connection | `http://agent-harness-install-ir:8000/v1` over the private backend network (Ollama is off) |
| Image | `ghcr.io/open-webui/open-webui:v0.14.3-slim` (no bundled embedding models) |
| Data | Docker volume `agent-harness-install-webui-data`, labelled as installer-owned |
| Background generation | Title, tag, follow-up, autocomplete and retrieval-query generation are off, so a single local model is not busy with side requests. Set `HARNESS_WEBUI_BACKGROUND_TASKS=1` to keep them. |

Open WebUI stores the connection and generation settings in its own database on
the first start, and the database wins over the environment afterwards. To
apply the installer's values again (for example after renaming
`HARNESS_IR_CONTAINER`), run `./install.sh webui enable --reset-config` once.
Settings changed in the Open WebUI admin pages are otherwise kept.

When the upstream is an external endpoint (`HARNESS_LLM_ROUTER_ENDPOINT`), the
Router is still placed on the private backend network so Open WebUI can reach it
by name.

## Environment

| Variable | Default |
|---|---|
| `HARNESS_WEBUI_PORT` | `3000` |
| `HARNESS_WEBUI_IMAGE` | `ghcr.io/open-webui/open-webui:v0.14.3-slim` |
| `HARNESS_WEBUI_CONTAINER` | `agent-harness-install-webui` |
| `HARNESS_WEBUI_VOLUME` | `agent-harness-install-webui-data` |
| `HARNESS_WEBUI_ADMIN_EMAIL` | `admin@example.com` |
| `HARNESS_WEBUI_BACKGROUND_TASKS` | unset (background generation off) |

A same-named container or volume that this installer did not create is never
reused, changed or removed; the command stops and says so.

## Uninstall

`./uninstall.sh` removes the container and the data volume. Pass
`--keep-webui-data` to keep the chat history; the password file is removed with
the state directory, so a reinstall generates a new password that does not apply
to the kept data (see Login).
