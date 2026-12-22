<!--
Copyright (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# OpenShell unit and offline regression test cases

This catalogue documents the OpenShell unit and offline regression tests:
what each case checks, why it matters and how to execute it. It does not
catalogue the existing host smoke/full-flow tests or live sandbox acceptance.

These are not all pure unit tests. They combine isolated functions, mocked CLI
and lifecycle operations, real local configuration processing, Node SQLite/FTS5
and a temporary loopback HTTP server. Docker, OpenShell, system services and
model downloads are mocked; a passing case does not prove the corresponding
live operation succeeds.

## Prerequisites and execution

Run from the Agent Harness Installer component directory on Linux, using Bash,
Node.js 24 (CI uses 24.21.0) and standard utilities including curl, GNU timeout,
flock and stat. No running Docker daemon, OpenShell gateway, GPU, model download
or external network is required. The tests create temporary HOME/state fixtures
and clean them up; no sudo or real deployment is needed.

### Run the complete offline gate

```bash
set -o pipefail
bash test/openshell-test.sh | tee openshell-offline.tap
bash test/installer-runtime-test.sh | tee installer-runtime.tap
```

The outer suite currently reports 80 cases. Three are wrapper cases that run
the managed-inference, lifecycle and model-default suites below. Their case
counts must not be added to the outer count as independent top-level results.

### Run a focused suite

| Scope | Command | Current cases |
|---|---|---|
| Installer bootstrap, profiles, failure guards, configuration publication and environment isolation | `bash test/installer-runtime-test.sh` | 38; see [runtime behavior coverage](README.md#installer-runtime-regression) |
| Startup, runtime, profiles, boundaries, removal and nested suites | `bash test/openshell-test.sh` | 80, including three nested-suite wrappers |
| Model selection and managed inference | `bash test/managed-inference-test.sh` | 33 |
| Model lifecycle, cleanup and CLI locking | `bash test/model-lifecycle-test.sh` | 40 |
| Telemetry (`observability enable\|disable\|show`) | `bash test/metrics-test.sh` | 63 |
| Open WebUI (`webui enable [router\|agent\|both]\|disable\|show`, `--with-webui[=router\|agent\|both]`) | `bash test/webui-test.sh` | 36 |
| Agent model defaults | `node --test test/model-defaults-test.mjs` | 7 offline; 9 with `HARNESS_TEST_REQUIRE_HERMES=1` in the Hermes image |

The Bash runners execute their registered cases in order; they do not currently
accept a case-name filter. Use the focused suite to reproduce a Bash failure.
Do not source the test scripts to invoke individual fixture functions.

Node supports a name filter, for example:

```bash
node --test --test-name-pattern='selection-only' test/model-defaults-test.mjs
```

Successful shell cases emit TAP `ok`; failures emit `not ok` and cause a nonzero
exit status. The Node runner reports pass/fail/skip separately. A skipped Hermes
case is not a pass. Use the TAP output for execution results rather than treating
this catalogue as a permanent pass report.

Both relevant PRs and relevant pushes to `main` run the same offline coverage in
the [quality-gates workflow](../../../.github/workflows/agent-harness-openshell.yml).
CI separates the suites into named steps and TAP artifacts rather than invoking
the nested wrappers: `HARNESS_TEST_SKIP_NESTED=1 bash test/openshell-test.sh`
runs the 77 direct cases; the other five suites run once in their own steps.
The all-in-one local command still runs 80 outer registrations as documented
above. CI additionally runs the reporting-helper tests described below.
CI triggers, syntax checks and prepared-runner instructions are described in
the [test README](README.md).

The Deep Agents Code onboarding regression injects a failed native inference
command and checks that its captured diagnostic and original exit status are
reported without turning the failure into a pass.
The sandbox-creation fixture also verifies dcode's Python in-memory/native
loopback compatibility settings and their absence from OpenClaw sandboxes.
That offline fixture checks only the sandbox-creation arguments; LIVE-09 in the
[live case catalogue](integration-tests.md#individual-cases-and-objectives)
verifies those settings permit real Dcode startup and native inference.

### Reporting-helper regression tests

Run `node --test --test-reporter=tap test/tap-summary-test.mjs` to verify the
[TAP summary helper](tap-summary.mjs). Its five registered cases cover:

| Registered test name | Objective |
|---|---|
| counts passing, failing and skipped cases without counting diagnostics | Separate executed/pass/fail/skip counts and retain skip reasons. |
| rejects empty, truncated, bailed out and inconsistent reports | Never accept absent plans, incomplete counts, duplicate plans or invalid numbering as complete evidence. |
| ignores indented subtests and treats TODO as unfinished validation | Avoid double counting nested TAP and do not turn unfinished tests into passes. |
| provides a reason for an unspecified skip | Explicitly identify a skip lacking a supplied explanation. |
| summary reports skips, missing files and failed process outcomes | Check totals, skip details, missing reports and non-successful runner outcomes. |

The summary runs even after suite failure and lists unavailable reports as
missing, not passed. Each suite's TAP report is uploaded with the job artifacts.
The Hermes cases now supply an explicit image-runtime skip reason.

The same CI step also runs nine offline safety tests for the developer
validation wrapper. Their objectives and execution command are documented with
the [developer entrypoint](integration-tests.md#developer-entrypoint-validate-local-changes).
They exercise mocked preparation and failure paths; they do not provision a
machine or execute live integration.

Run `node --test test/hosted-openshell-report-test.mjs` for the automatic hosted
workflow's reporting checks. These cover successful evidence, missing/failed
stages, skipped outcomes, invalid TAP, receipt identity, unavailable measurements,
public-runner cost assumptions and real subprocess failure propagation.
Five cleanup regressions also cover retrying leftover acceptance profiles with
the recorded root, preserving the default deployment, failed retries, absent
or archived profiles, invalid roots and symlink rejection. They invoke command
doubles, not real sandbox deletion; ownership verification remains in the
production uninstaller.
They use disposable local files and do not install OpenShell or certify a
GitHub-hosted deployment. See the [hosted workflow](README.md#automatic-github-hosted-live-validation)
for acceptance and cost-evidence requirements.

## Startup, runtime, profiles and boundaries

Source and execution: [openshell-test.sh](openshell-test.sh),
`bash test/openshell-test.sh`.

The **case reference** names the registered fixture function (or the inline
registration label). Parameterized variants have separate rows so their
expected outcomes are visible. These references are not CLI filter arguments.

| Case reference | Test case | Objective / expected result |
|---|---|---|
| `startup_fresh` | Fresh OpenClaw startup | Export the private SQLite temp path before Node and initialize real on-disk FTS5 successfully. |
| `startup_inherited_temp` | Inherited SQLite temp path | Replace an inherited path with the sandbox-safe private directory. |
| `startup_private_temp` | Existing SQLite temp directory | Restrict permissions to mode 700. |
| `startup_restart` | OpenClaw restart | Preserve configuration, gateway token and database content. |
| `startup_model_switch` | Restart after model selection | Honor the durable new model despite the original sandbox environment. |
| `startup_blocked_temp` | Temp-directory creation failure | Fail before Node starts rather than continue without usable temporary storage. |
| `startup_permissions_failure` | Temp-directory permission failure | Fail before Node starts when private permissions cannot be established. |
| `dcode_startup` | Deep Agents Code startup | Configure and persist its provider model; verify Qwen request overrides are scoped to that model. |
| `legacy_model_readiness` | Existing sandbox without model marker | Verify each agent can use its native persisted config as a readiness signal when upgrading an image created before `.harness-model.json`. |
| Hermes config changes are staged and atomically published | Hermes startup | Keep the installed dependency home stable, publish staged YAML before defaults/readiness metadata, and preserve owner-only config permissions. |
| `runtime_default` | Non-interactive runtime omitted | Keep host as the default. |
| `runtime_supported host openclaw` | Explicit host runtime | Continue accepting the existing host deployment mode. |
| `runtime_supported openshell openclaw` | OpenClaw sandbox support | Accept this runtime/agent combination. |
| `runtime_supported openshell deepagents-code` | Deep Agents Code sandbox support | Accept this runtime/agent combination. |
| `dcode_connect_args` | Deep Agents Code connection | Supply the placeholder API key for the connection without persisting it. |
| `runtime_supported openshell hermes` | Hermes sandbox support | Accept this runtime/agent combination. |
| `runtime_supported openshell invalid-agent` | Unsupported agent | Reject the combination with the intended diagnostic. |
| `runtime_supported invalid openclaw` | Invalid runtime | Reject an unknown runtime. |
| `profile_paths` | Per-agent state locations | Keep agent profile paths separate. |
| `profile_valid` | Valid saved profile | Load the recorded deployment identity. |
| `profile_workspace` | Saved workspace selection | Use the recorded workspace instead of caller defaults for OpenShell commands. |
| `profile_creation_persists_workspace` | New profile creation | Persist the selected workspace for later operations. |
| `profile_missing` | Missing profile | Fail explicitly rather than fabricate deployment identity. |
| `profile_symlink` | Symlinked profile | Reject an unexpected state-file target. |
| `profile_invalid` (malformed JSON) | Invalid profile syntax | Reject malformed persisted JSON. |
| `profile_invalid` (wrong agent) | Profile for another agent | Reject identity belonging to a different agent. |
| `profile_invalid` (invalid owner) | Invalid ownership field | Reject an invalid owner identifier. |
| `profile_invalid` (newline in model) | Invalid model field | Reject control characters in the saved model. |
| `owned` | Matching ownership label | Accept the resource belonging to the recorded owner. |
| `unowned` | Mismatched ownership label | Reject operations on an unrelated resource. |
| `unavailable` | Gateway unavailable | Do not treat failed ownership inspection as authorization. |
| `resource_case sandbox` (present) | Sandbox discovery | Find the named sandbox in a valid response. |
| `resource_case sandbox` (absent) | Sandbox absence | Return absence for a valid empty list. |
| `resource_case provider` (present) | Provider discovery | Find the named provider in a valid response. |
| `resource_case` (paginated) | Incomplete discovery | Reject a response with another page rather than assume absence. |
| `resource_case` (malformed JSON) | Invalid discovery syntax | Reject malformed resource JSON. |
| `resource_case` (unexpected schema) | Invalid discovery structure | Reject a response without the expected resource list. |
| `resource_unavailable` | List command fails | Distinguish discovery failure from absence. |
| `version_case "$HARNESS_OPENSHELL_VERSION"` | Supported CLI version | Accept the pinned OpenShell version. |
| `version_case "${HARNESS_OPENSHELL_VERSION}-different"` | Unsupported CLI version | Reject a different installed version. |
| `invalid_bind` | LAN bind requested | Reject non-loopback publication in OpenShell mode. |
| `invalid_port invalid` | Non-numeric IR port | Reject invalid port text. |
| `invalid_port 0` | IR port below range | Reject port zero. |
| `invalid_port 65536` | IR port above range | Reject a port outside the valid range. |
| `invalid_publication` (LAN) | Docker all-interface binding | Reject actual publication on `0.0.0.0`. |
| `invalid_publication` (IPv6) | Additional IPv6 binding | Reject extra all-interface IPv6 exposure even with a loopback IPv4 binding. |
| `invalid_publication` (wrong port) | Published-port mismatch | Reject a Docker mapping that differs from the recorded endpoint. |
| `invalid_publication` (missing) | No published endpoint | Reject missing Docker publication. |
| `missing_ir` | Missing router container | Fail instead of reporting usable inference. |
| `model_response` (served model) | Exact model advertised | Accept the requested model through the local HTTP fixture. |
| `model_response` (unserved model) | Different model advertised | Reject a response that does not contain the requested model. |
| `model_response` (HTTP 503) | Inference discovery unavailable | Reject an HTTP failure. |
| `model_response` (malformed JSON) | Invalid model-discovery response | Reject malformed JSON. |
| `removal_success` | Owned removal | Delete resources in order and archive identity state. |
| `removed_sandbox_allows_ir_port_change` | Port change after scoped removal | Do not let the removed sandbox's stale provider record block the new port. |
| `removal_unowned` | Unowned removal request | Perform no deletion. |
| `removal_pending` | Remote deletion incomplete | Retain ownership and provider state for retry. |
| `removal_deletes_orphaned_profile` | Provider already absent | Remove the orphaned local provider profile. |
| `removal_profile_failure_retains_identity_for_retry` | Profile cleanup failure | Retain the ownership record needed for another attempt. |
| `removal_uses_installation_lock` | Concurrent install/removal | Use the per-agent installation lock during removal. |
| `runner_failure_propagation` | Intermediate assertion failure | Ensure an earlier failed assertion cannot be masked by a later successful command. |
| Docker build context includes model configuration helper | Build-input wiring | Check the helper's inclusion, Dockerfile copy and Dcode installer dispatch text; this is not an image build. |
| Deep Agents sandbox pins the validated LangGraph API dependency | Build-input wiring | Check that the sandbox-only installer constraint is present; this is not an image build. |
| Deep Agents sandbox pin check rejects incomplete configuration | Negative build-input checks | Reject missing agent guard or dependency version even when the constraint export is present. |
| Dcode provider policy allows its pinned Python and avoids nested interpreter | Dcode runtime wiring | Check provider-policy and connection-command text for pinned Python, transient key/update flags and `--no-interpreter`; this is not a live network check. |
| installer documents runtime | Installer help | Keep the runtime option in CLI help. |
| uninstaller documents runtime | Uninstaller help | Keep the runtime option in CLI help. |
| invalid runtime CLI fails before setup | Real CLI entrypoint | Reject an invalid runtime without starting setup. |
| host connect is rejected | Unsupported host connection | Fail with the OpenShell-specific connection diagnostic. |
| sandbox removal requires consent | Destructive-command consent | Reject sandbox removal without confirmation. |
| scoped sandbox removal requires OpenShell runtime | Invalid cleanup combination | Reject `--sandbox-only` with host runtime. |
| live suite requires explicit opt-in | Live-test safety | Refuse live execution without the opt-in variable. |
| interactive policy adds only sandbox-local PTY paths to the base policy | Policy structure | Verify the interactive policy differs only by `/dev/ptmx` and `/dev/pts`, ignoring comments/blank lines. |
| `policy_paths` | Agent policy selection | Select the base policy for OpenClaw and the interactive policy for Hermes and Deep Agents Code. |
| sandbox policy docs cover static and live updates | Policy customization documentation | Check static installation, live network updates, full-policy replacement, startup-only filesystem semantics and upstream references. |

The remaining three outer registrations invoke entire suites:

| Registration | Objective |
|---|---|
| managed Qwen inference regression suite | Propagate the result of the managed-inference suite into the offline gate. |
| model switch and complete uninstall regression suite | Propagate the result of the lifecycle/CLI suite into the offline gate. |
| Qwen local-model defaults regression suite | Propagate the result of the Node model-default suite into the offline gate, including reported skips. |

## Model selection and managed inference

Source and execution: [managed-inference-test.sh](managed-inference-test.sh),
`bash test/managed-inference-test.sh`. Service, download and container operations
are fixture-driven, not live OVMS or GPU tests.

| Case reference | Test case | Objective / expected result |
|---|---|---|
| `default_model` | Fresh OpenShell defaults | Select Qwen and the snapshot exporter without creating state during selection. |
| `host_model` | Host model selection | Preserve the requirement for an explicit/reusable model rather than add a host fallback. |
| `explicit_model` | Explicit model | Leave the requested model unchanged. |
| `explicit_exporter` | Explicit exporter | Leave the requested exporter unchanged. |
| `explicit_hub` | Non-default hub | Do not assign an incompatible Qwen fallback. |
| `external_model` | External endpoint | Do not assign the fresh managed Qwen fallback. |
| `registered_model` | Existing OVMS registry | Do not silently replace an existing model. |
| `saved_model` | Repeated install | Reuse the saved shared model. |
| `saved_override` | Explicit change after saved selection | Let the explicit model take precedence. |
| `invalid_saved` | Invalid saved model | Fail explicitly on invalid saved state. |
| `symlink_saved` | Symlinked saved model | Reject an unexpected state-file target. |
| `profile_model` | Older agent profile | Prefer the shared selection over an outdated agent profile. |
| `fresh_provisioning` | Fresh install and rerun | Persist the selection and avoid provisioning again on rerun. |
| `existing_provisioning` | Existing inference | Validate services without replacing them. |
| `partial_provisioning` | Partial deployment | Require explicit repair rather than silently reconstruct services. |
| `docker_unavailable` | Docker discovery failure | Do not mistake a command failure for a fresh host. |
| `invalid_route` | Route mismatch | Fail without provisioning or persisting an incorrect model. |
| `lan_provisioning` | LAN publication | Fail before provisioning against an exposed endpoint. |
| `skip_lan_prompt` | OpenShell setup interaction | Skip the host-only LAN-publication prompt. |
| `backend_response ready` | Valid managed backend | Accept the exact ready model with private networking and loopback publication. |
| `backend_response lan` | Exposed OVMS | Reject managed OVMS LAN publication. |
| `backend_response network` | Backend-network mismatch | Reject incompatible IR/OVMS networking. |
| `backend_response unready` | Model not ready | Reject an unready managed model. |
| `router_proxy` | Proxy bypass lists | Preserve both bypass lists and add the managed backend hostname. |
| `cached_snapshot` | Cached snapshot registration | Repair missing tokenizer EOS while preserving existing stop IDs and unrelated configuration; remain idempotent and write the managed IR route. |
| `snapshot_download cpu` | CPU graph-generation path | Invoke native OVMS graph generation and repair tokenizer EOS before registration. |
| `snapshot_download gpu` | GPU graph-generation path | Invoke the GPU graph-generation path and repair tokenizer EOS before registration. |
| `snapshot_download failure` | Graph generation fails | Retain downloaded weights and report failure. |
| `snapshot_download no-graph` | Success without graph output | Reject incomplete graph generation despite a successful command exit. |
| `cli_install` | Full installation CLI | Provision inference before the sandbox and reuse it on rerun. |
| `cli_inference` | Inference-only CLI | Apply the Qwen default without installing an agent. |
| `cli_mismatch` | Selected-model readiness failure | Retain pending-transition information when validation fails. |
| `cli_host` | Host CLI compatibility | Preserve the original host installation flow and exporter. |

## Model lifecycle, cleanup and CLI locking

Source and execution: [model-lifecycle-test.sh](model-lifecycle-test.sh),
`bash test/model-lifecycle-test.sh`. Model/service/resource operations are mocked.
Locking and CLI-entrypoint fixtures exercise local processes, not simultaneous
real sandbox operations.

| Case reference | Test case | Objective / expected result |
|---|---|---|
| `switch_both` | Coordinated model switch | Update/restart the agent fixtures and preserve token/history data; not a live cross-agent switch. |
| `source_roundtrip` | Source selection persistence | Preserve hub, exporter, revisions and conversion configuration across reruns. |
| `delayed_startup` | Sandbox Ready before agent startup | Wait for model readback instead of treating sandbox readiness as application readiness. |
| `select_served_model` | Managed serving selection | Register only the new serving model while retaining previous cached weights. |
| `qwen_alias` | Bare Qwen name | Resolve the alias to the preconfigured OpenVINO source. |
| `external_model_id_is_preserved` | External model ID | Preserve the identifier verbatim. |
| `ir_port_change_is_rejected_before_backend_update` | Port change with active sandbox | Reject before modifying shared inference. |
| `model_sync_locks_agents_without_sandboxes` | Absent sandbox during sync | Still lock the relevant recorded agent profiles. |
| `retry_transition` | Interrupted switch | Retain the old selection and resume the pending target on retry. |
| `pending_conflict` | Different model during recovery | Prevent overwriting an interrupted transition. |
| `legacy_image` | Incompatible older image | Fail before modifying shared inference. |
| `complete_uninstall` | Full removal | Remove all owned deployment data by default. |
| `explicit_host_agent_selection` | Explicit host harness | Prefer explicit selection to the recorded installed agent. |
| `full_openshell_with_host_agent` | Recorded host agent in full cleanup | Do not use the sandbox selector to choose which recorded host agent is removed. |
| `failed_uninstall` | Cleanup failure | Retain models and recovery information. |
| `scoped_uninstall` | Sandbox-only removal | Preserve shared services and model data. |
| `owned_runtime_remove` | Owned OpenShell runtime | Remove its gateway service, package and state. |
| `owned_runtime_loads_node` | Cleanup dependency ordering | Load Node before inspecting runtime ownership. |
| `shared_runtime_refused` | Unrelated sandbox | Block gateway and CLI purge. |
| `preexisting_runtime` | Pre-existing OpenShell | Do not claim ownership or remove it. |
| `runtime_other_workspace` | Other-workspace runtime containers | Block package removal when another workspace depends on it. |
| `runtime_global_resource_check sandbox` | Other-workspace sandbox | Block global removal based on all-workspace discovery. |
| `runtime_global_resource_check provider` (present) | Provider without a sandbox | Block global removal even if only the unrelated provider remains. |
| `runtime_global_resource_check provider` (paginated) | Incomplete global list | Block removal when another page exists. |
| `runtime_global_resource_check sandbox` (malformed) | Invalid global JSON | Block removal on malformed discovery output. |
| `runtime_global_resource_check provider` (invalid schema) | Invalid global list shape | Block removal instead of treating an invalid list as empty. |
| `runtime_purge_failure` (receipt registration) | Package purge fails | Retain the ownership receipt needed for retry. |
| `runtime_sudo_authorization_failure` | Missing sudo authorization | Fail before stopping the owned gateway. |
| `runtime_purge_failure` (restoration registration) | Package purge fails after gateway stop | Attempt to restore the gateway. This registration runs the same fixture as the receipt case. |
| `runtime_purge_and_restore_failure` | Gateway restoration also fails | Report the manual recovery required. |
| `owned_service_retry` | Owned gateway startup interrupted | Retry service startup during installer reruns. |
| `register_owned_gateway` | Fresh gateway registration | Register local package TLS with the CLI. |
| `validate_all_profiles` | Multiple recorded profiles | Include all recorded agents in complete cleanup. |
| `reject_unowned_profile` | One profile fails ownership | Validate all profiles before deleting the first sandbox. |
| `no_profiles_without_node` | Host-only cleanup | Do not require Node to inspect absent sandbox profiles. |
| `deployment_lock_serializes_mutations` | Concurrent deployment changes | Serialize mutations with a lock outside the removable state root. |
| `status_and_connect_skip_deployment_lock` | Read/connect dispatch | Bypass deployment locking and prerequisite setup. |
| `missing_option_values_fail_promptly` | Missing CLI values | Fail within the timeout with intended diagnostics rather than hang. |
| `connect_works_while_deployment_is_locked` | Connections during mutation | Connect to different agent fixtures while another process holds the deployment lock. |
| `group_refresh_precedes_deployment_lock` | Docker-group reexecution | Preserve arguments and refresh permissions before lock acquisition; verify the replacement mutation holds the lock. |

## Open WebUI (`webui`)

Source and execution: [webui-test.sh](webui-test.sh), `bash test/webui-test.sh` (36 cases). It emits TAP and runs in the
`offline` job of `agent-harness-openshell.yml`, where `tap-summary.mjs` reports it as "Open WebUI".
It runs the real `./install.sh webui ...` entry point as a subprocess against stateful fake `docker`,
`curl`, `hermes`, `ss` and `flock` executables and a temporary HOME, so nothing touches the host. It checks the
recorded `docker` calls and resulting state; it does not start the Open WebUI image or prove that it
reaches the Router, which needs a live deployment.

| Case | Objective / expected result |
|---|---|
| Enable | Create the container with the Router URL, loopback-only publication, installer labels, the admin email and the supplied password and key, and background generation off; keep the password and key out of argv, the output and the state directory; attach the Router to the backend network. |
| Idempotence | A second `enable` leaves the running container alone, and a later email or password change in the environment neither recreates it nor changes the recorded email. |
| Changed setting | A new port recreates the container and keeps the data volume. |
| `--reset-config` | Passed to one start only: the container is replaced by one without the flag, and a later plain `enable` leaves it alone. |
| Failed image pull | A changed setting with an unpullable image leaves the running container in place. |
| `HARNESS_WEBUI_BACKGROUND_TASKS=1` | Leaves Open WebUI's background generation at its default. |
| Foreign container or volume | Refuse to reuse them and never remove them, including on `disable`. |
| Missing Router, invalid port or email, unknown verb or option | Fail before any Docker change. |
| `disable` | Remove the container, keep the volume; `--delete-data` also removes the volume. |
| `show` | Print URL and admin email, never the password or key; `--show-password` is rejected. |
| Missing or weak credentials | Each of the admin email, password and secret key is required (also when empty), and the key needs 32 characters; `enable` and `--with-webui` fail naming the variable before any Docker change, enabled marker or prerequisite setup. |
| Failed first start | If the image cannot be pulled, no admin email is recorded, so a retry with another email records that one. |
| Failed container start | The leftover container and the empty volume created for it are removed, so the retry creates a fresh volume and records its own email. |
| Failed recreate | A replacement that cannot start leaves no container behind but keeps the data volume and recorded email; the retry creates the container again. |
| Backend network cleanup | Remove the network only once nothing is attached. |
| Agent connection: enable | `webui enable both` writes the managed `API_SERVER_*` block (owner-only, other `.env` lines kept, 64-character generated key), starts the gateway (without the deployment lock held), recreates Open WebUI with both connections and one stored-settings reset, adds the gateway address to `NO_PROXY`, and keeps the key out of argv, the output and the state directory. A bare `webui enable` means `agent`, which does the same with the Hermes connection alone. |
| Agent connection: modes | `agent` passes only the Hermes URL and key (no Router connection); switching to `both`, back to `agent` and to `router` each resets the stored connections once, a repeated `both` changes nothing, and the gateway is not restarted by a switch. |
| Agent connection: idempotence and router mode | A second `enable agent` changes nothing (no recreate, no second gateway, same key); `enable router` removes the block, stops the gateway it started, returns to the Router-only connection with one reset, and a second `enable router` changes nothing. |
| Agent connection: foreign settings | `API_SERVER_*` set outside the managed block is never overwritten, and a gateway the installer did not start is never restarted. |
| Agent connection: retry | A retry after a failed `enable agent` still resets Open WebUI's stored connections once, because the applied connection is recorded only after a successful start. |
| Agent connection: guards | Agent mode is refused while Open WebUI is published beyond loopback (unless `HARNESS_WEBUI_AGENT_ALLOW_REMOTE=1`), in OpenShell mode (both name `--with-webui=router`) and without Hermes; an unknown mode, the removed `webui agent` verb and `--with-webui-agent` fail; `--with-webui` is validated before any prerequisite setup. |
| Agent connection: lifecycle | `webui disable` stops the API server and removes the managed `.env` block (the agent setting is kept), `enable` writes it and starts the gateway again; a changed API port restarts the gateway the installer started; the uninstall teardown stops it and removes the block. |
| Agent connection: Router wiring | A Hermes `model.base_url` that is not the Router's URL (such as the hosted default) is warned about; the Router URL, with or without a trailing slash, is not. |

## Telemetry (`observability`)

Source and execution: [metrics-test.sh](metrics-test.sh), `bash test/metrics-test.sh`.
Docker and the Hermes and OpenClaw CLIs are replaced by shell functions or stub executables and every case uses a
temporary HOME, so nothing touches the host. These cases do not prove that a
real Router container can write its telemetry file, that an agent
exports spans, or that Jaeger displays them; those need a live deployment.

[metrics-cli-test.sh](metrics-cli-test.sh) (`bash test/metrics-cli-test.sh`, 9
cases; its own CI step) additionally runs the real `./install.sh observability ...` entry point as a
subprocess against stateful fake `docker`, `hermes`, `flock` and `curl`
executables: the enable/disable round trip, `--keep-jaeger`, a foreign Jaeger
container, an unreachable Docker daemon, an already-disabled plugin, the
combined disable ordering, rejection of unsafe input, and `--help` running
no command. It checks exit
codes and resulting state, not real containers.

| Case reference | Test case | Objective / expected result |
|---|---|---|
| `parse_defaults` | Flag defaults and forms | Check scope, `sqlite` and content `off` defaults; accept `--flag value` and `--flag=value`. |
| `parse_rejections` | Invalid, unsafe and misplaced arguments | Reject bad targets, backends, content modes, endpoints with credentials or a query string, out-of-range ports, repeated and valueless flags. |
| `router_toggle` | Router enable/disable | Rewrite only the telemetry block, create the JSONL file and restart the Router. |
| `router_setting_survives_config_regeneration` | Config regeneration | Keep the chosen Router telemetry backend when the installer rewrites `config.yaml`. |
| `router_without_config_defers` | No generated Router config yet | Record the choice and defer it to the next install without restarting anything. |
| `router_rewrite_keeps_blocks_after_telemetry` | Blocks after `telemetry:` | Preserve configuration that follows the telemetry block. |
| `harness_enable_disable` | Hermes plugin lifecycle | Install and enable the plugin, write the managed config and state, then disable and remove the config. |
| `harness_managed_jaeger` | Managed Jaeger | Start, reuse and remove the loopback-only container when no `--endpoint` is given. |
| `harness_refuses_foreign_config` | Unmanaged `hermes_otel.yaml` | Refuse to overwrite a file this installer did not write. |
| `jaeger_port_mismatch_is_rejected` | Existing Jaeger with other ports | Fail instead of reusing a container that is not published on exactly the two configured loopback ports (wildcard, IPv6-any, wrong or extra ports). |
| `openclaw_enable_disable` | OpenClaw lifecycle (stub CLI) | Install the plugin once, merge the `diagnostics` config pointing at the receiver with content capture on, start the receiver; disable turns the exporter and plugin off and stops the receiver; a later enable re-enables the installed plugin without a second install. |
| `openclaw_jaeger_and_foreign_exporter` | OpenClaw with Jaeger and a foreign exporter | Point the exporter at the Jaeger OTLP base URL and stop the receiver; refuse to overwrite a `diagnostics.otel` exporter this installer did not set up; reject `--content preview` with Jaeger. |
| `receiver_stores_filtered_spans` | OTLP receiver | Decode hand-built OTLP protobuf (plain, chunked and gzip bodies), keep only the OpenClaw spans it needs, honour the content modes, answer 415 for JSON and 404 for other paths, drop tool arguments and system instructions unless content is on, and answer 400 for a negative `Content-Length` or an oversized chunk. |
| `openclaw_disable_needs_installer_ownership` | OpenClaw disable without a recorded enable | Leave the user's own exporter and plugin alone. |
| `only_one_harness_exporter_is_recorded` | Two agents, one exporter | Refuse to enable another agent while one owns the exporter; `show` and `disable` follow the recorded owner. |
| `openclaw_failed_enable_can_be_disabled` | OpenClaw enable that fails midway | Record the enable first so `disable` turns the exporter off and stops the receiver. |
| `foreign_jaeger_is_never_reused_or_removed` | Jaeger ownership | Refuse to reuse, and leave in place on removal, a same-named container without the installer's label. |
| `docker_query_failure_is_not_absence` | Docker query failure | Fail instead of treating a failed container query as an absent container. |
| `rejected_endpoint_is_not_echoed` | Endpoint errors | Never print the rejected endpoint, which may carry credentials. |
| `saved_settings_are_resolved_before_validation` | Saved harness settings | Let `--endpoint` or a repeated `--backend` reuse saved settings; reject only genuinely unusable combinations. |
| `router_state_is_unchanged_when_file_preparation_fails` | Router prerequisites | Leave the saved Router state unchanged when the file settings or Docker query fail. |
| `disable_fails_when_the_plugin_cannot_be_disabled` | Plugin disable failure | Fail and keep config and state when Hermes is missing or `plugins disable` fails, unless the plugin lists as already disabled. |
| `wal_checkpoint_busy_is_reported` | `--clean` with a busy store | Report that the write-ahead log may still hold deleted text. Skipped without `python3`. |
| `all_target_rolls_the_router_back_when_the_harness_fails` | Combined-target failure handling | Validate harness options before the Router changes, and revert a Router change made by the command when the harness fails. |
| `all_target_disable_reaches_the_router_after_a_harness_failure` | Combined-target disable | Still disable the Router when the harness cannot be disabled, and exit non-zero with the harness left enabled for a retry. |
| `plugin_source_is_validated` | Plugin reference | Accept a catalog name or `owner/repo[/plugin]`; reject anything else. |
| `plugin_ref_pins_the_install` | Exact-commit pin | Accept only a full lowercase 40-character SHA and pass it to the plugin install as `--ref`; an empty ref installs the catalog's own pin. |
| `router_file_is_not_world_writable` | Telemetry file mode | Use group-writable 664 (666 only when requested), refuse 664 when the primary group is root, and reject other modes. |
| `router_enable_rejects_a_container_without_the_group` | Router created by an older installer | Fail before changing state when the container lacks the group needed to write the file. |
| `all_target_fails_before_touching_the_harness` | Combined-target ordering | Check the Router first so a failure leaves the harness unchanged. |
| `host_gid_ignores_a_switched_primary_group` | Group id source | Use the account's primary group, not the current effective group after a re-run under another group. |
| `remapped_docker_warns_about_the_664_file` | Rootless or remapped Docker | Warn that the 664 file may not be writable; stay silent for 666 and normal Docker. |
| `router_file_is_rotated_when_large` | Rotation and cleaning | Rotate once above the size limit, keep one generation at mode 600, treat leading zeros as decimal, reject oversize values, remove the rotated file on `--clean` and never follow a symlink. |
| `sqlite_warns_about_exporter_env` | Stray exporter variables | Warn that exporter variables in the shell may export traces despite `--backend sqlite`. |
| `router_state_reverts_when_rewrite_fails` | Failed config rewrite | Restore the previous saved state. |
| `unsupported_harness_is_reported` | Non-Hermes agent or OpenShell | Skip the harness with a reason while still applying the Router. |
| `dispatch` | Deployment locking | Skip the lock for `show`; take it for `enable` and `disable`, in any runtime. |
| `show_surfaces_a_failed_plugin_load` | Plugin dependency import failure | Warn, with the `hermes gateway restart` remedy, when Hermes's error log shows the plugin's last load failed and no later load succeeded; stay quiet otherwise or while disabled. |
| `show_does_not_summarise_a_stale_store_under_jaeger` | Local store under the Jaeger backend | Summarise the store under sqlite; under Jaeger say spans go to the endpoint and skip the store's counts, which would be left over from an earlier backend. |
| `enable_keeps_saved_harness_settings` | Re-running `enable` | Keep saved backend, endpoint and content unless named again. |
| `foreign_config_fails_before_side_effects` | Foreign config ordering | Fail before starting Jaeger or touching the plugin. |
| `managed_config_removal_is_marker_gated` | Config removal | Remove only a file that carries the installer's marker. |
| `parse_disable_options` | `disable` options | Accept `--clean` and `--keep-jaeger`; reject misuse and conflicts. |
| `router_disable_clean_is_opt_in` | Disable keeps data | Keep the JSONL unless `--clean`, restrict a kept file to mode 600, reopen it on enable and never follow a symlink. |
| `harness_disable_clean_empties_store` | Hermes local store | Empty the SQLite store in place and summarise it, with control characters removed. Skipped without `python3`. |
| `harness_keep_jaeger_on_disable` | `--keep-jaeger` | Leave the container running (recorded as kept, not active) until a later disable. |
| `kept_jaeger_survives_a_later_enable` | Kept Jaeger and a later enable | Not remove it unless the user switches away from Jaeger after reusing it. |
| `clean_failures_are_reported` | Failed `--clean` | Report the failure instead of claiming the data was cleaned. |
| `content_capture_warns_for_remote_endpoints` | Content capture and endpoint | Warn only when prompt text would leave this machine. |
| `router_summary_lists_providers` | `show` output | Print totals and a per provider/model breakdown with control characters removed. |

## Agent model defaults

Source and execution: [model-defaults-test.mjs](model-defaults-test.mjs),
`node --test test/model-defaults-test.mjs`. These cases run the configuration
helper against temporary files, not an LLM.

| Registered test name | Objective / expected result |
|---|---|
| Qwen OpenClaw defaults cover catalog, request parameters and lean prompt | Verify 65536 context, 4096 output cap, sampling/thinking/prompt settings, preservation of unrelated values and idempotence. |
| explicit OpenClaw overrides survive initial application and restarts | Preserve explicit catalog, sampling, thinking, prompt and tool settings. |
| user edits to generated defaults survive later restarts and model changes | Retain edits rather than overwrite them as managed defaults. |
| switching away removes managed Qwen tuning and restores generic catalog defaults | Remove unchanged Qwen defaults, restore generic budgets and reapply Qwen defaults when selected again. |
| non-Qwen models retain existing configuration | Preserve existing budgets/tool settings without injecting Qwen-specific thinking defaults. |
| selection-only updates do not modify agent defaults | Leave configuration unchanged and do not create the managed-default tracking file. |
| pre-existing empty configuration sections retain their identity and ordering | Keep existing empty sections and stable serialization across applications and model changes. |
| Hermes Qwen defaults normalize into actual custom-provider request overrides | In the Hermes runtime, verify YAML settings, real provider normalization into request overrides, idempotence and removal of unchanged defaults when switching away. |
| Hermes explicit overrides survive restart and switching away | In the Hermes runtime, preserve explicit context, sampling, output and reasoning overrides across restart and model changes. |

### Hermes runtime-dependent cases

The final two cases remain registered in every run with explicit skip reasons.
The normal offline host/CI run executes seven cases and reports two image-required skips; it does not
probe or invoke Hermes, even if it is installed. Explicit Hermes mode requires
the pinned runtime at `/home/node/.local/bin/hermes` and fails if it is missing.

The separate automatic **Hermes image runtime gate** builds the production
image and requires a complete, nonempty passing TAP report without failures or
skips (currently nine cases). To reproduce it from the
component directory (Docker and network access required for the build):

```bash
set -euo pipefail
docker build --build-arg HARNESS_AGENT=hermes -f openshell/Dockerfile -t harness-hermes-validation .
docker run --rm --network none \
  --cap-drop ALL --security-opt no-new-privileges \
  --tmpfs /tmp:rw,nosuid,nodev,size=256m \
  --mount "type=bind,source=$PWD/test/model-defaults-test.mjs,target=/opt/harness/model-defaults-test.mjs,readonly" \
  --env HARNESS_TEST_REQUIRE_HERMES=1 \
  --env HARNESS_TEST_MODEL_CONFIG=/opt/harness/model-config.mjs \
  harness-hermes-validation \
  node --test --test-reporter=tap /opt/harness/model-defaults-test.mjs \
  | tee hermes-defaults.tap
node test/tap-summary.mjs --require-no-skips hermes-defaults.tap
```

The image supplies Node, the pinned Hermes Python/YAML runtime, real Hermes
provider modules, and the current production helper. A host Python/PyYAML
installation alone is not equivalent. Test configurations are temporary and no
active sandbox is accessed. Build dependencies need network access; test
execution does not. This does not replace the opt-in prepared-runner gate for
live inference and lifecycle behavior.

## Interpretation and maintenance

- These tests do not certify live filesystem/network enforcement, host reboot
  persistence, browser chat, latency, model-driven tool use or a live coordinated
  model switch. Validate those separately.
- Static policy/build-input assertions check wiring, not effective permissions
  or a successful container build.
- When adding or changing a registered case, update its catalogue row in the
  same change. Keep parameterized variants and runtime skips explicit.
- Use source registrations and TAP output to identify cases. Table order and
  case counts are descriptive, not stable test IDs.
- Store commit-specific execution evidence in CI artifacts or a separate
  acceptance report; do not replace objectives with permanent "passed" labels.
