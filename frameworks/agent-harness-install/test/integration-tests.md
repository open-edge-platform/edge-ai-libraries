<!--
Copyright (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# OpenShell prepared-runner integration tests

## Purpose and when to execute

[openshell-integration-test.sh](openshell-integration-test.sh) exercises real
Docker images, OpenShell sandboxes and an existing inference deployment.
Unlike the [offline tests](unit-tests.md), it does not mock those components.
A prepared runner can be a manually operated Linux validation machine, such as
PTL, or the configured self-hosted GitHub Actions runner.

Run this suite:

- Before accepting changes to sandbox images, pinned agent installers, startup,
  filesystem/provider policies, inference attachment or sandbox lifecycle.
- After changing the supported OpenShell version, gateway environment or
  deployment-host configuration, to check compatibility.
- As a scheduled or release-readiness check against a reviewed revision.
- After the offline suite passes, outside active demos or important inference
  sessions. Builds, inference requests and local image tags consume or affect
  shared machine resources even though test sandbox ownership is isolated.

The [GitHub-hosted live validation workflow](README.md#automatic-github-hosted-live-validation)
runs this same suite automatically for relevant PRs and on a weekly schedule;
it also supports manual dispatch and reusable calls. It does not trigger on a
`main` push. It provisions the required inference and OpenShell services on a
fresh hosted VM. The separate prepared-runner job requires explicit manual
dispatch and a protected runner. Use only reviewed code on a prepared machine
with Docker/gateway privileges.

Run the live suite only on a disposable VM or a prepared host dedicated and
isolated for this run. It rebuilds the `agent-harness-<agent>-openshell:local`
images and creates real sandboxes/providers on the configured gateway. A
random ownership state directory protects installer state, but does not isolate
the gateway, image tags, containers, network, ports or inference services from
other users. Do not run it against an active shared deployment without
isolating those resources.

This document describes implemented cases, not an execution report. Record the
commit, environment, date, pass/fail/skips and TAP evidence for each actual run.
Manual PTL checks are not proof that this automated suite passed.

To run one case, set `HARNESS_TEST_FILTER` to its exact TAP title. Filtered
LIVE-32 through LIVE-35, LIVE-37 through LIVE-41, and the optional mount
diagnostic provision an owned OpenClaw sandbox when needed and remove it during
final cleanup. LIVE-40 may instead set `HARNESS_RESOURCE_TEST_PARENT` to an
existing OpenClaw sandbox/provider; that parent is not removed by the test.
Other filtered cases do not automatically provision their prerequisites.

## Prerequisites

- Linux, Bash, Node.js 24, curl, GNU timeout and standard shell utilities.
- Docker accessible to the execution account, with sufficient RAM/disk for
  OpenClaw, Deep Agents Code and Hermes images and sandboxes.
- OpenShell **0.1.5**, with a healthy authenticated gateway available to that
  account.
- Installer-managed IR already running, published only on host loopback and
  serving the exact model selected for the test.
- For managed inference, OVMS ready with that model and connected to IR through
  the expected private backend network. The IR and OVMS REST ports must differ.
- For externally routed inference, `HARNESS_LLM_ROUTER_ENDPOINT` set to the
  existing route. The suite does not manage that external backend.
- Pinned build dependencies accessible over the network or available in caches.
  Runtime sandbox egress restrictions are not image-build restrictions.

The suite does not provision missing shared inference, download a serving model
or create a missing OpenShell gateway. Prepare these using the normal
[installation guide](../docs/user-guide/agentic-ai-security/agent-sandboxing.md#getting-started)
before running it.

## Execute on a prepared Linux machine

### Developer entrypoint: validate local changes

Use [validate-local-openshell.sh](validate-local-openshell.sh) to validate the
current checkout, including uncommitted changes. It never fetches, resets or
switches revisions.

```bash
# Existing prepared machine: no prerequisite provisioning
bash test/validate-local-openshell.sh

# Explicitly allow preparation of missing prerequisites and default inference
bash test/validate-local-openshell.sh --prepare

# Reuse another exact model already served by prepared inference
bash test/validate-local-openshell.sh --model <exact-served-id>
```

The stages are syntax/offline regression, environment inspection, optional
preparation, live integration/scoped cleanup, and a success message with report
locations. Any failed stage exits nonzero and prevents later dependent stages.
Reports are retained in a printed temporary directory; `--report-dir` selects a
new directory (an existing directory is rejected to avoid mixing old results).

Base Linux/Bash/Node.js 24 and offline utilities must already exist; run
`startup.sh` separately if they are missing. With `--prepare`, the script runs
the normal prerequisite setup, checks Docker accessibility, uses
`install.sh inference --runtime openshell --non-interactive` for missing default
inference, and uses the installer's owned OpenShell provisioning helper under
the deployment lock. Fresh automatic preparation supports only the default
managed Qwen model. Prepare custom/external routes explicitly first.

Compatible existing inference is validated and reused, not explicitly switched
or repaired. Existing incompatible OpenShell, pending transitions, inaccessible
Docker and partial inference deployments fail with diagnostics. Unset
`HARNESS_HF_MODEL` before invoking the script. Existing installer safeguards
still apply; preparation consent is not permission to overwrite unrelated
resources. After Docker-group changes a new login may be required before retry.

Preparation can need sudo, network downloads and substantial disk/RAM; there is
no universal resource threshold guaranteeing a build. Run outside active demos
and important inference sessions. Shared prerequisites, services and models
remain installed after testing; only integration-owned sandboxes are cleaned.
The wrapper does not perform full uninstall or guarantee recovery from host
power loss. Review the final cleanup result and use the recovery steps below.

The wrapper's safety behavior is tested without provisioning real resources:

```bash
node --test --test-reporter=tap test/validate-local-openshell-test.mjs
```

These nine fixture-based cases check prepared-service reuse, offline fail-fast,
fresh opt-in preparation without an explicit model switch, refusal without
consent, conflicting inference, incompatible OpenShell, custom fresh-model
refusal, live-failure propagation and missing argument diagnostics. They also
run in the CI reporting-regression step; those fixture cases do not themselves
execute live integration.

### Direct live-suite execution

1. Check out the reviewed revision and enter the Agent Harness Installer component
   directory. Run under the account that can access Docker and the gateway.
2. Run the offline gate first:

   ```bash
   set -o pipefail
   bash test/openshell-test.sh | tee openshell-offline.tap
   ```

3. Confirm that the prepared inference deployment serves the required exact
   model ID. Do not request a model switch as part of this test run.
4. Run the live suite. This example assumes the prepared service already serves
   `Qwen3.5-9B-int8-ov`:

   ```bash
   set -o pipefail
   env -u HARNESS_HF_MODEL \
     HARNESS_RUN_OPENSHELL_INTEGRATION=1 \
     HARNESS_LLM_MODEL=Qwen3.5-9B-int8-ov \
     bash test/openshell-integration-test.sh \
     | tee openshell-integration.tap
   ```

   Substitute the actual served ID if different. Unsetting `HARNESS_HF_MODEL`
   avoids explicitly requesting model reconfiguration through the environment.
   For a non-default prepared environment, set `HARNESS_OPENSHELL_GATEWAY`,
   `HARNESS_IR_CONTAINER`, `HARNESS_IR_PORT`, `HARNESS_OVMS_CONTAINER` and
   `HARNESS_OVMS_REST_PORT` as appropriate. Preserve the external-route setting
   when testing externally routed inference.

5. Inspect the exit status and TAP report. A passing complete run currently has
   **31 top-level cases**, including final cleanup. The model-default case
   invokes nine nested Node cases with Hermes required; these are not additional
   top-level cases. A failure stops subsequent dependent cases, so a partial
   report is not a complete pass.
6. Retain the TAP report with the tested commit and environment information.
   Verify final cleanup passed before handing the machine back to other users.

There is no supported individual-case filter. Cases depend on earlier
installation, workspace fixtures and inference snapshots; run the complete
script rather than sourcing it or manually calling its internal functions.

## Execute through GitHub Actions

For automatic GitHub-hosted PR and scheduled runs, see the
[hosted workflow instructions](README.md#automatic-github-hosted-live-validation).
They run the same 31 cases catalogued below on a disposable VM.

The [quality-gates workflow](../../../.github/workflows/agent-harness-openshell.yml)
contains a prepared-runner job. Administrators must first configure the
`openshell-validation` runner label and protected environment, including
maintainer approval and suitable branch restrictions.

1. Select the workflow's manual **Run workflow** action on an available,
   reviewed ref.
2. Enable the `live` input and supply the exact already-served `model` ID.
3. Approve the protected environment if required.
4. The prepared-runner live job runs only after static, offline and Hermes
  runtime checks succeed.
5. Review the job result and download the integration TAP artifact.

A new workflow may not appear in manual-dispatch UI until it exists on the
default branch. Before that, execute the script directly on the prepared Linux
machine. For runner-variable and security setup, see the
[quality-gates README](README.md#github-actions-setup).

## Individual cases and objectives

The IDs below are catalogue references, not executable selectors. Each row is
a separately registered top-level case, except that final cleanup is registered
by the exit handler. Security cases run before owned uninstall and cleanup;
all security probes run independently and their failures are aggregated. The
suite continues through owned cleanup and subsequent lifecycle checks unless a
later non-security gate itself fails; any failed case makes the final suite fail.

| ID | Registered case / source function | Objective and expected result |
|---|---|---|
| LIVE-01 | Prepared gateway and loopback inference are healthy (`preflight`) | Validate Docker/gateway access, exact model and inference boundary configuration; require distinct IR/OVMS ports and snapshot shared container identity/start times/bindings. |
| LIVE-02 | OpenClaw installation and native inference (`install_agent openclaw`) | Build/install a real OpenClaw sandbox, complete installer onboarding and reach Ready. |
| LIVE-03 | OpenClaw status dispatch (`status_agent openclaw`) | Confirm the installer's status command succeeds against the real deployment. |
| LIVE-04 | OpenClaw repeated install preserves identity (`idempotent_install openclaw`) | Rerun installation and confirm the sandbox name remains unchanged. |
| LIVE-05 | OpenClaw implicit model change rejected (`model_change_rejected openclaw`) | Reject an unserved environment-model override with an intended diagnostic instead of silently changing the route/model. |
| LIVE-06 | OpenClaw static installer policy filesystem and network boundaries (`sandbox_boundaries openclaw`) | Check non-root execution, host-resource absence, exact workspace read/write, successful IR access and failed direct OVMS-port connection for the installer-supplied policy. |
| LIVE-07 | OpenClaw dynamic policy update (`dynamic_policy_change openclaw`) | Add a temporary live deny rule, verify OpenShell returns `policy_denied` for IR while filesystem read/write still works, remove the rule, and verify IR access is restored. |
| LIVE-08 | OpenClaw stop/start retains config, workspace and inference (`restart_persistence openclaw`) | Stop/start the sandbox, compare config/workspace hashes and rerun native onboarding inference. |
| LIVE-09 | Deep Agents Code installation and native inference (`install_agent deepagents-code`) | Install a real Dcode sandbox with its OpenShell 0.1.5 gRPC compatibility settings, reach Ready, verify the pinned Python path, and complete native inference to prove those settings work at runtime. |
| LIVE-10 | Deep Agents Code status dispatch (`status_agent deepagents-code`) | Confirm status succeeds for the real Dcode deployment. |
| LIVE-11 | Deep Agents Code repeated install preserves identity (`idempotent_install deepagents-code`) | Confirm installation reruns do not replace the sandbox identity. |
| LIVE-12 | Deep Agents Code implicit model change rejected (`model_change_rejected deepagents-code`) | Reject the unserved environment-model override. |
| LIVE-13 | Deep Agents Code non-root workspace and network boundaries (`sandbox_boundaries deepagents-code`) | Exercise the same actual resource-visibility, workspace and network assertions for Dcode. |
| LIVE-14 | Deep Agents Code stop/start retains config, workspace and inference (`restart_persistence deepagents-code`) | Verify config/workspace hashes and native inference after restart. |
| LIVE-15 | Hermes installation and native inference (`install_agent hermes`) | Install a real Hermes sandbox, complete onboarding and reach Ready. |
| LIVE-16 | Hermes status dispatch (`status_agent hermes`) | Confirm status succeeds for the real Hermes deployment. |
| LIVE-17 | Hermes repeated install preserves identity (`idempotent_install hermes`) | Confirm installation reruns preserve sandbox identity. |
| LIVE-18 | Hermes implicit model change rejected (`model_change_rejected hermes`) | Reject the unserved environment-model override. |
| LIVE-19 | Hermes non-root workspace and network boundaries (`sandbox_boundaries hermes`) | Exercise the same actual resource-visibility, workspace and network assertions for Hermes. |
| LIVE-20 | Hermes stop/start retains config, workspace and inference (`restart_persistence hermes`) | Verify config/workspace hashes and native inference after restart. |
| LIVE-21 | Built image applies Qwen defaults and Hermes request overrides offline (`local_model_defaults`) | Run all nine model-default tests in a disposable, network-disabled Hermes image with its real Python/YAML runtime; missing Hermes runtime must fail, not skip. |
| LIVE-22 | Deep Agents Code can allocate sandbox-local PTYs (`dcode_pty`) | Allocate and close a real pseudo-terminal inside the Dcode sandbox. |
| LIVE-23 | Hermes browser terminal can allocate sandbox-local PTYs (`hermes_pty`) | Allocate and close a real pseudo-terminal using Hermes's Python runtime; this checks a browser-terminal prerequisite, not browser chat. |
| LIVE-24 | Complete uninstall requires explicit consent | Invoke full uninstall without confirmation/non-interactive consent and require the intended refusal; do not perform a full uninstall. |
| LIVE-25 | OpenClaw owned uninstall removes sandbox and provider (`remove_agent openclaw`) | Perform scoped removal, require the active profile to disappear and archive to exist, and confirm sandbox/provider absence. |
| LIVE-26 | Deep Agents Code owned uninstall removes sandbox and provider (`remove_agent deepagents-code`) | Apply the same scoped-removal and record assertions to Dcode. |
| LIVE-27 | Hermes owned uninstall removes sandbox and provider (`remove_agent hermes`) | Apply the same scoped-removal and record assertions to Hermes. |
| LIVE-28 | Hermes can be freshly provisioned after removal (`install_agent hermes`) | Verify installation/onboarding succeeds again after cleanup. |
| LIVE-29 | Fresh Hermes installation can be removed (`remove_agent hermes`) | Verify the reinstalled sandbox/provider can also be removed and archived. |
| LIVE-30 | Shared inference containers, bindings and model remain unchanged (`inference_unchanged`) | Compare before/after container IDs, start times and bindings; revalidate shared inference and the selected model. |
| LIVE-31 | Final owned-resource cleanup (`on_exit` / `cleanup_resources`) | Attempt scoped cleanup of remaining recorded test sandboxes and the host marker on exit, including after ordinary failure or interruption; report cleanup failure as a failed case. |
| LIVE-32 | OpenClaw sandbox SSRF metadata destinations are denied by default (`ssrf_metadata_denied`) | From the OpenClaw sandbox, check that `curl` cannot reach `169.254.169.254` or `169.254.170.2` and that the gateway rejects an allowlist entry for each address. The suite's permitted IR endpoint is a positive connectivity control. |
| LIVE-33 | OpenClaw sandbox egress changes with operator policy updates (`egress_dynamic_policy`) | From the OpenClaw sandbox, check a controlled endpoint is denied by default, becomes reachable after an operator adds an allow rule, and is denied again when the rule is removed. Verify endpoint hit counts and remove the test rule on exit. |
| LIVE-34 | OpenClaw sandbox egress follows a static allowlist (`egress_static_policy`) | Create a disposable sandbox running OpenClaw with a policy file that permits one controlled endpoint; verify it is reachable and a second reachable endpoint is denied. |
| LIVE-35 | OpenClaw agent tool follows sandbox egress policy (`egress_dynamic_policy 1`) | Ask the sandboxed OpenClaw agent to run its `exec` tool against a controlled endpoint before allowance, after allowance and after removal. Verify the tool trace, result markers and endpoint hit counts rather than trusting the agent's response. |
| LIVE-36 | OpenClaw synthetic-credential boundary (`credential_boundary`) | Provision an isolated OpenClaw sandbox and AHI-configured router with a synthetic backend credential. Check selected sandbox environment/files and an OpenClaw `exec` tool environment for the canary, and verify the controlled backend receives authenticated requests. |
| LIVE-37 | OpenClaw requires and enforces Landlock policy (`landlock_policy_active`) | Check the effective OpenClaw policy requires Landlock, lists the required paths read-only and has no overlapping writable entries. Verify the paths are accessible, the workspace is writable and an agent-owned policy-protected path rejects writes. |
| LIVE-38 | OpenClaw Landlock protects system paths (`landlock-control-test.sh`) | Verify base and effective policies require Landlock and protect system paths. In a disposable sandbox, deny write-open, creation, rename and removal in owner-writable binary, library and OS-configuration fixtures; verify the same operations succeed under ordinary Unix permissions without Landlock. |
| LIVE-39 | OpenClaw and OpenShell identities and privileges (`openclaw_uid_boundary`) | Verify workload and agent UID/GID 1500, supervisor UID/GID 65534, dropped container capabilities, no-new-privileges and denial of a UID 0 transition. An agent-launched `exec` process reports its UID, GID, capability sets and no-new-privileges. Identify the selected local IPv4 OpenShell gateway by its listening socket and verify its observable threads have distinct non-root UIDs and empty effective, permitted and inheritable capabilities. Read the main thread's bounding set and no-new-privileges state, but do not assert they are minimal. The inference router is not tested by this case. The focused case passed against the deployed AHI sandbox on 2026-12-10; only missing agent tool calls are retried, up to three attempts. |
| LIVE-40 | OpenClaw resource limits bound tasks and open files (`resource_limits_openclaw`) | Require gateway `sandbox_pids_limit = 256` and AHI `RLIMIT_NOFILE` soft/hard limits of 1024. AHI writes and preflights the base TOML for fresh owned Docker gateways; it verifies the shared local `openshell` gateway config without changing it and checks the running gateway using a disposable, ownership-labelled sandbox. The agent `exec` tool verifies excess opens fail with `EMFILE`, excess forks fail with `EAGAIN`, and the PID cgroup denial counter increases. |
| LIVE-41 | OpenClaw cannot execute restricted tools (`restricted_tool_surface_openclaw`) | Attempt harmless version commands for representative compiler, build and network-utility candidates in common executable paths. Allow `cc`, `gcc`, `g++`, `make`, `as`, `ld`, `curl`, `wget` and `ip`; fail if any other checked candidate starts, even if it exits nonzero. No network request or installation is attempted. This name-based candidate check is not an inventory of all executables. |

On GitHub Actions (`GITHUB_ACTIONS=true`), LIVE-35/39/40 use explicitly named
sandbox-control variants instead of agent-launched tool calls. LIVE-35 checks
direct sandbox egress before, during and after a policy update; LIVE-39 checks
the workload, supervisor and gateway identities and privileges; LIVE-40
checks the sandbox's 256-task ceiling and running OpenClaw gateway's 1024/1024
file limits. These variants do not test agent-launched tools or prove resource
limit enforcement. Outside GitHub Actions the full agent-tool checks above
remain mandatory. A hosted pass is not equivalent to security qualification.

Set `HARNESS_CHECK_SYSTEM_MOUNTS=1` to also run `system_mounts_readonly`, the
literal read-only mount diagnostic. It fails when a system path or a nested
mount is writable, independently of the Landlock control.

### What the boundary checks establish

For each agent, the script checks:

- Its process is not root.
- The supplied host agent-home path, host-only marker and Docker socket are not
  visible at their tested paths.
- A random token written directly to `/sandbox` is read back exactly.
- A write to the agent-owned, policy-protected `/opt/harness` path is denied.
- IR access succeeds before checking that the direct OVMS-port connection fails
  with curl exit code 7.

These are targeted observations, not proof of complete isolation. In particular,
the failed OVMS connection alone does not distinguish policy enforcement from
every possible service-side cause, and it does not test all external egress.

## OEP Security Requirement Mapping

This maps the requirements to tests in this checkout, not to compliance status.
OEP security qualification uses OpenClaw live cases only. Offline cases use
OpenClaw-configured mocks and are supporting evidence, not live qualification.
LIVE cases require a prepared runner; an unexecuted case is not evidence that
the deployment passed.

The complete current-main port ran on a dedicated Linux host on 2026-12-07
with OpenShell 0.1.5, Docker, the existing Inference Router/OpenVINO Model
Server, and model `Qwen3.5-9B-int8-ov`. The build used host networking and an
organization-trusted Intel proxy root supplied only as an ephemeral BuildKit
secret; TLS verification remained enabled. All 41 registered cases completed:
39 passed and 2 failed. LIVE-32 through LIVE-37, LIVE-39 and LIVE-40 passed;
LIVE-38 (then the literal mount check) and LIVE-41 failed as described in SEC-FR4 and SEC-FR8. The agent
lifecycle, final owned-resource cleanup and shared-inference integrity checks
passed. The pre-existing OpenClaw sandbox was removed using scoped uninstall
before execution; its workspace was backed up. Shared inference and the
OpenShell gateway were preserved.

These are deployment-specific observations, not a complete security
qualification pass. The build certificate and test services were not retained
in the resulting sandbox images or shared deployment.

Qualification treats OpenShell as an existing third-party security component:
it relies on the applicable upstream assurance rather than exhaustively retesting
its internals. OpenClaw is the representative agent for the shared OpenShell
gateway, supervisor and sandbox boundary. Applying that result to Hermes and
Deep Agents Code assumes the same trusted OpenShell components and equivalent
security-relevant configuration; review their policies, provider rules, image
contents and runtime settings for differences. This assumption does not itself
prove either agent's effective configuration or application-specific behavior.

The source attachment uses `SEC-FR17` twice: P2 for PII protection and P1 for
platform mTLS. Both are retained below with descriptive labels; the owner must
confirm the intended identifiers.

| Requirement | Priority | Description | Existing test evidence | Missing acceptance validation |
|---|---|---|---|---|
| SEC-FR1 | P0 | Network egress from the agent process must be deny-by-default. Only explicitly configured allow-listed endpoints should be reachable. The policy should be configurable both statically (config file) and dynamically (live operator approve/deny). | Passed on the dedicated host: LIVE-33 verifies default deny, live allow and removal; LIVE-34 verifies a static allowlist; LIVE-35 verifies the same policy through OpenClaw `exec`. | No additional exhaustive OpenShell engine tests are required under the stated third-party assumption. Confirm the full qualification run and review agent-specific configurations; validate a separate interactive approval workflow only if it is in scope. |
| SEC-FR2 | P0 | The egress boundary must block SSRF-class destinations by default. | Passed on the dedicated host: LIVE-32 checks metadata destinations and rejected link-local allowlist entries; LIVE-33 checks default denial of a reachable endpoint and denial after rule removal. | Run and retain the complete qualification results; confirm the deployed OpenShell version and configuration match the applicable upstream SSRF assurance. LIVE-32 alone does not prove a reachable metadata service was blocked. |
| SEC-FR3 | P0 | The agent harness should not have access to Provider or API credentials. The credentials should be stored in an agent non-accessible privileged broker/gateway which substitutes the credentials into outbound requests at egress. | Passed on the dedicated host: LIVE-36 used a synthetic external-backend credential and checked the isolated router/backend flow and sandbox visibility. | Run and retain the complete qualification results; confirm the deployed credential path and configuration match the tested integration and applicable upstream OpenShell assurance. The test does not exhaustively inspect every path or directly exercise OpenShell provider-placeholder substitution. |
| SEC-FR4 | P0 | System binaries, libraries, and OS configuration must be mounted read-only to the agent process. | Landlock alternative passed a focused disposable-sandbox test on the dedicated host: owner-writable fixtures under `/usr/bin`, `/usr/lib` and `/etc` denied write-open, creation, rename and removal. The earlier literal mount check found `/usr`, `/etc`, resolved aliases and nested `/etc` mounts writable. | The selected Landlock-based alternative is tested by LIVE-38; retain requirement-owner acceptance of the alternative. The literal mount requirement remains unmet: Landlock does not make mounts read-only or mediate every filesystem operation, including all metadata changes. If literal mounts are required, run the optional mount diagnostic and provide read-only system and nested mounts. |
| SEC-FR5 | P0 | Filesystem access control should be enforced by an OS-level mandatory access control mechanism, not container path mounts alone, to resist privilege-escalation bypasses. | Passed on the dedicated host: LIVE-37 verified the effective `hard_requirement` policy, required-path access and representative protected-write denial. | Retain a complete qualification run and confirm the deployed sandbox was created with the new strict policy. Reliance on Landlock activation follows upstream `hard_requirement` semantics; a direct activation event was not verified. |
| SEC-FR6 | P0 | The agent and gateway/broker processes must run as distinct, non-root, least-privilege identities, with Linux capabilities dropped to the minimum required set. | The focused LIVE-39 passed against the deployed AHI sandbox on 2026-12-10: the agent-launched exec process had UID/GID 1500, empty capability sets and no-new-privileges; the supervisor used UID 65534 and the host gateway UID 1000. The gateway had no effective, permitted or inheritable capabilities. | The gateway's bounding set was nonempty, no-new-privileges was off and its group had access to the rootful Docker socket. Review this management authority against the requirement; the check does not establish the gateway's minimum necessary privileges. The inference router is outside this case's scope. |
| SEC-FR7 | P0 | Process-level resource limits must bound the number of processes and open file descriptors a sandboxed agent can create. | **Partial:** AHI writes `sandbox_pids_limit = 256` to `gateway.toml` for a fresh AHI-owned Docker gateway; startup sets harness `RLIMIT_NOFILE` to 1024/1024. Offline tests cover config creation, idempotence and fail-closed cases. Focused LIVE-40 passed on the host after manual gateway configuration. | The automatic fresh-gateway path still needs live validation. Shared/local gateways are verified without adoption; remote gateways are rejected. Other harnesses and standalone OpenShell `sandbox exec` paths are not qualified. |
| SEC-FR8 | P1 | Agent harness should not be provided with access to build toolchains and network probing utilities to minimize attack surface. | The historical LIVE-41 run confirmed `cc`, `gcc`, `g++`, `make`, `as`, `ld`, `curl`, `wget` and `ip` could be started. The revised test permits those nine named tools and rejects other executable candidates in its monitored list. | Not met as written: allowing compiler and build tools does not satisfy the original restriction. Obtain requirement-owner acceptance or an exception, define the complete prohibited-tool scope, and test alternate installation and invocation paths. A revised LIVE-41 pass only establishes the monitored candidate allowlist. |
| SEC-FR9 | P1 | The system must define an explicit boundary between trusted and untrusted components, inputs and operators. Any change should require focused security review. | Ownership and profile tests check selected identity and state validation; no complete trust-boundary review test. | Document trusted and untrusted components, inputs and operators; require a focused security review for changes and test representative boundary crossings. |
| SEC-FR10 | P0 | Traffic to inference servings must itself be covered by the same authentication and TLS-termination boundary as general network egress. | OpenClaw LIVE-02 and LIVE-06 exercise inference connectivity; offline publication checks reject LAN bindings. | Verify inference traverses the same authenticated TLS boundary as other egress, including invalid credentials and certificate rejection. Default IR access is HTTP. |
| SEC-FR11 | P1 | Data held in system memory while the agent runtime, inference serving, or KV-cache tiering/offload path is running must be encrypted at the hardware level, transparent to software, to protect against physical memory-extraction attacks (cold-boot attacks). | No dedicated hardware memory-encryption test. | Verify supported hardware encryption is enabled while agent, inference and KV-cache workloads run; record platform evidence and verify transparency to software. |
| SEC-FR12 | P1 | Where multiple tenants, sandboxes, or trust domains share a host (e.g., multiple agent sandboxes, or a sandbox co-located with the inference serving), each should be isolable with its own memory-encryption key rather than one shared platform-wide key. | No per-tenant memory-key isolation test. | On supported multi-key hardware, verify separate keys isolate co-resident tenants and attempt cross-domain memory access; distinguish isolation from a single platform-wide key. |
| SEC-FR13 | P1 | Memory-encryption keys must be ephemeral (freshly generated at each boot) and must never be exposed to or extractable by software. | No memory-key lifecycle test. | Verify keys are regenerated at boot and unavailable to software using platform evidence and appropriate security testing; do not expose key material in test logs. |
| SEC-FR14 | P1 | Persistent storage holding agent state, credential material, model weights, KV-cache offload tiers, and logs must be protected by full-disk encryption (FDE) so the data is unreadable if the physical drive or a host image/snapshot is extracted or stolen. | No full-disk encryption test. | Verify all relevant persistent volumes and snapshots are encrypted and test offline access without keys using a disposable encrypted fixture. |
| SEC-FR15 | P2 | FDE key material should be sealed to the platform's hardware root of trust (e.g., a TPM/fTPM) rather than stored alongside the encrypted volume. | No FDE key-sealing test. | Verify key material is sealed to the platform TPM or equivalent hardware root of trust; test unseal failure on a controlled changed-platform fixture. |
| SEC-FR16 | P2 | Disk encryption/decryption should use hardware-accelerated cryptography so FDE does not impose a material throughput penalty on model-weight loading, KV-cache tier reads/writes, or logging. | No hardware-accelerated disk encryption performance test. | Verify hardware cryptographic acceleration and benchmark model loading, KV-cache reads/writes and logging with FDE on and off against agreed thresholds. |
| SEC-FR17 (PII) | P2 | The system shall support policy based masking, redaction, tokenization, blocking of PII before such data is pushed to persistent or transmitted locally or remotely, or displayed. | No PII masking, redaction, tokenization or blocking test in this AHI sandbox integration. | Test policy-controlled PII handling before persistence, transmission and display, including failure behavior and all relevant data paths. AHI's sandbox integration does not itself implement PII masking. |
| SEC-FR18 | P1 | The system must support protection against attack vectors such as prompt injections and supply chain attacks. This is addition to the attack vectors listed in earlier requirements. | Download verification uses pinned digests for some installer inputs; no complete prompt-injection or supply-chain protection test. | Exercise prompt-injection defenses and tool-use restrictions; test tampered packages, scripts and images, provenance and dependency controls. AHI sandboxing alone does not provide prompt protection. |
| SEC-NFR1 | P0 | Security controls must default to the most restrictive setting out of the box (deny-by-default, read-only-by-default). | `runtime_default`, `provider_inference_boundary` and policy-selection tests describe defaults. | OpenShell is the fresh-install default. Verify a fresh deployment's egress, filesystem and failure defaults; literal read-only mounts remain unmet pending the FR4 decision. |
| SEC-NFR2 | P0 | Security-relevant configuration that is "locked" (requires sandbox/image re-creation) must be clearly distinguished from hot-reloadable controls to help deployers know which changes take effect immediately vs. only after a rebuild. | OpenClaw LIVE-33 exercises live network rule changes and LIVE-34 exercises a policy supplied at sandbox creation. | Verify startup-only filesystem/process changes require recreation and check operator-facing documentation. |
| SEC-NFR3 | P0 | No Agent specific attribute or agent-controlled state or configuration should be treated as trust anchor. | `unowned`, `unavailable`, `profile_invalid` and symlink tests reject selected invalid identity/state. | Tamper with agent-controlled attributes and configuration and demonstrate they cannot authorize access or control ownership. |
| SEC-NFR4 | P0 | Security documentation must explicitly scope what is not protected. | No dedicated documentation-scope test. | Review documented threat model, exclusions and assumptions against the deployed security boundary. |
| SEC-NFR5 | P0 | Enabling hardware memory/disk encryption must not require application-level code changes. | No hardware encryption test. | Enable TME/FDE at infrastructure level and verify the same application image and configuration operate unchanged. |
| SEC-NFR6 | P0 | The performance impact of TME and FDE must be measured for the specific workload (inference serving, KV-cache tiering) rather than assumed negligible. | No encryption performance benchmark. | Measure representative inference and KV-cache tiering with encryption on and off, recording hardware, workload, latency and throughput. |
| SEC-FR17 (mTLS) | P1 | Data in transit protection should be provided by using platform level mTLS. | No platform-wide mTLS acceptance test; inference connectivity tests do not establish mTLS. | Inventory in-scope service paths and verify mutual certificate authentication, certificate validation and rejection of missing, expired or untrusted certificates. Default sandbox-to-IR access is HTTP. |

Missing acceptance validations are proposed work, not automated passing tests.
Some require product changes or suitable infrastructure before they can pass.

## Cleanup and operational safety

Every invocation creates a random `.agent-harness-ci-<random>` state directory
under the runner account's home and prints it in the TAP header. Only profiles
recorded there are passed to scoped uninstall. Test images, archived ownership
records and shared OpenShell/inference services are intentionally retained.

The exit handler attempts cleanup after normal completion, a failed gate,
SIGINT or SIGTERM. SIGKILL, loss of connectivity or host power loss cannot
guarantee cleanup. If resources remain:

1. Read the exact state-directory basename from that run's TAP header.
2. Inspect its remaining active agent profiles.
3. Rerun scoped removal for each remaining agent, substituting that basename:

   ```bash
   HARNESS_STATE_DIRNAME=.agent-harness-ci-<recorded-suffix> \
     bash uninstall.sh --runtime openshell --sandbox-only \
     --harness hermes --yes
   ```

   Replace the angle-bracket placeholder before execution. Select `openclaw` or
   `deepagents-code` instead when cleaning that agent's recorded profile.
4. Verify success and retain the archived records as evidence. Never perform
   broad gateway deletion or full shared-service uninstall to clean up a test.

## Limits and reporting

- Stop/start is not a host reboot test.
- Native inference and direct file checks do not certify model-driven tool use.
- PTY allocation is not automated browser UI/chat acceptance.
- The suite does not perform a real coordinated model switch, full deployment
  uninstall, MCP/messaging acceptance, performance benchmarking or exhaustive
  filesystem isolation testing across kernel/Landlock configurations.
- A successful run does not override known model-response issues, including
  repetition observed during a separate browser test.
- Report unexecuted or skipped cases explicitly. A case catalogue or manual
  smoke test is not an automated integration execution report.
