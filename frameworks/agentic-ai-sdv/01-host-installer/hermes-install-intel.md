> **DEMO ONLY — NOT FOR PRODUCTION USE.** These materials are for
> demonstration/evaluation only; use synthetic data in isolated test environments,
> and do not connect to live business/payment systems or use real sensitive data.

# Hermes + a local model — Setup Guide

Point Hermes at a **local, OpenAI-compatible** model (your vLLM server on the
Intel GPU) so the agent runs against local inference instead of a cloud
provider. Current Hermes releases support this natively via the top-level
`model:` block — no fork, no code overlay, no hand-edited YAML.

> Host provisioning (Intel GPU drivers, podman, OMIX container prereqs) is a
> separate concern — see [`README.md`](./README.md).

`hermes-hybrid-setup.sh` automates the whole thing: it installs vanilla Hermes
at the **pinned release** in [`hermes-pinned.version`](./hermes-pinned.version)
(re-syncs if the checkout drifts) and sets the default model with
`hermes config set`. In the normal flow you don't even call it directly —
`../install.sh agent setup` / `demo setup` do it for you.

---

## 0. What you need first

- `curl` on your PATH (only needed to run the official Hermes installer).
- A local OpenAI-compatible server. In this repo that's the vLLM server from
  [`../02-local-inferencing`](../02-local-inferencing) (`deploy.sh up <model>`),
  which serves `http://localhost:<port>/v1`.

---

## 1. Install Hermes and point it at your local model

```bash
# Install vanilla Hermes first if you don't have it, then configure the model:
./hermes-hybrid-setup.sh --run-installer \
  --model Qwen3.6-35B-A3B --base-url http://localhost:8000/v1
```

If `hermes` is already installed, drop `--run-installer`:

```bash
./hermes-hybrid-setup.sh --model Qwen3.6-35B-A3B --base-url http://localhost:8000/v1
```

On success it sets the default model and verifies it. Under the hood this is
just:

```bash
hermes config set model.default  Qwen3.6-35B-A3B
hermes config set model.provider custom
hermes config set model.base_url http://localhost:8000/v1
hermes config set model.api_mode chat_completions
hermes config set model.api_key  EMPTY          # local vLLM ignores this
```

**Useful flags** (`--help` for the full list):

| Flag | Effect |
|---|---|
| `--dry-run` | Show every action, change nothing |
| `--model NAME` | Default model name (must match what your server serves) |
| `--base-url URL` | Local endpoint, e.g. `http://localhost:8000/v1` |
| `--provider NAME` | Provider label (default `custom`) |
| `--api-key KEY` | API key to send (default `EMPTY`; vLLM ignores it) |
| `--api-mode MODE` | `chat_completions` (default) or `responses` |
| `--context-length N` | Model context window (default `65536`; Hermes needs ≥64K) |
| `--max-tokens N` | Max output tokens (default `8192`) |
| `--run-installer` | Install vanilla Hermes first (fresh machine) |
| `--hermes-tag TAG` | Override `HERMES_PIN_TAG` from `hermes-pinned.version` |
| `--hermes-commit SHA` | Pin to a specific upstream commit instead of the release tag |
| `--installer-url URL` | Use a specific `install.sh` instead of the one derived from the pin |

**Release pin.** By default every install uses `HERMES_PIN_TAG` from
`hermes-pinned.version` (currently **v2026.8.31**). Re-running
`install.sh agent setup` or `demo setup` re-invokes the official installer with
`--branch <tag>` when the git checkout under `~/.hermes/hermes-agent` does not
match that release. Bump the pin only after smoke-testing gateway, MCP, and demo chat.

**The installer follows the pin too.** `https://hermes-agent.nousresearch.com/install.sh`
always serves the installer from upstream `main`, and an installer is only
guaranteed to work against the tree it shipped with. After v2026.8.31 upstream
moved dependency installation into a `pm/` package that exists on `main` but in
none of the tagged releases, so the latest installer against a pinned checkout
fails with `awk: cannot open .../hermes-agent/pm/lock.json` followed by
`No module named 'pm'` → `pm install failed`. The script therefore fetches
`scripts/install.sh` from the repo **at the pinned ref**
(`raw.githubusercontent.com/NousResearch/hermes-agent/<ref>/scripts/install.sh`)
rather than from the CDN. The CDN is used only when nothing is pinned. Override
with `--installer-url URL` or `HERMES_INSTALLER_URL`.

> **Idempotent.** `hermes config set` is a no-op when the value already matches,
> so re-running is safe.

`./install.sh doctor` reports whether the installed Hermes checkout matches the pin.

Prefer the native CLI directly? `hermes model` gives an interactive picker, and
`hermes config set model.<key> <value>` sets any field non-interactively.

---

## 2. Run the local model

In this repo:

```bash
cd ../02-local-inferencing
./deploy.sh up <model>       # serves http://localhost:<port>/v1
curl http://localhost:<port>/v1/models   # sanity check — expect a JSON model list
```

The port for each model lives in `../02-local-inferencing/deploy.conf`
(`VLLM_PORT`). `install.sh` reads it and passes the matching `--base-url`
automatically.

> **Context window.** Hermes requires a 64K-token minimum. Pick a model/serve
> config with a ≥64K context window (the default `--context-length` is 65536).

---

## 3. Verify it works

```bash
hermes config get model.default    # -> your model name
hermes config get model.base_url   # -> http://localhost:<port>/v1
hermes                             # start chatting against the local model
```

Or check everything at once:

```bash
hermes config show
```

Watch your local server's log light up as you chat — every turn now goes to the
local endpoint.

---

## 4. Switching models / clearing the config

- **Switch models:** re-run with a different `--model`/`--base-url`, or
  `../install.sh agent setup --model <other>` (reads the port from
  `deploy.conf`).
- **Clear the local endpoint** (fall back to your configured cloud default):

```bash
hermes config unset model.base_url
```

  `../install.sh demo reset` does this for you as part of tearing the demo down.

> After changing the model config, restart anything long-running that caches it —
> e.g. the gateway (`../install.sh agent down` then `agent setup`, or
> `systemctl --user restart hermes-gateway.service`).

---

## 5. Troubleshooting quick hits

- **Errors/timeouts on local turns** → is the local server running? Test:
  `curl http://localhost:<port>/v1/models` — you should get a JSON model list.
  Check `base_url` ends in `/v1`.
- **Model won't initialize / context error** → the served context window is
  below Hermes' 64K minimum. Serve with a larger context or lower Hermes'
  expectation via `--context-length` at setup time.
- **`hermes` still not found after `--run-installer`** → the installer didn't put
  `hermes` on PATH; open a new shell or check `~/.local/bin` is on `PATH`.
- **Auth fails with `invoke_jwt_expiring` right after login** → your machine
  clock is wrong. Fix it (`timedatectl`), then `hermes auth add nous` again.
