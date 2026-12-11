#!/usr/bin/env bash
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# Opt-in tests for a prepared runner; never provision or uninstall shared inference.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ "${HARNESS_RUN_OPENSHELL_INTEGRATION:-}" != 1 ]]; then
  printf 'Set HARNESS_RUN_OPENSHELL_INTEGRATION=1 on a prepared Linux runner.\n' >&2
  exit 2
fi
: "${HARNESS_LLM_MODEL:?Set HARNESS_LLM_MODEL to an exact model ID already served by IR}"
for command in node docker openshell curl timeout; do
  command -v "$command" >/dev/null || { printf 'Missing prerequisite: %s\n' "$command" >&2; exit 2; }
done
[[ "$(uname -s)" == Linux ]] || { printf 'Linux is required.\n' >&2; exit 2; }

export HARNESS_STATE_DIRNAME="${HARNESS_ACCEPTANCE_STATE_DIRNAME-.agent-harness-ci-$(node -e 'console.log(require("node:crypto").randomBytes(8).toString("hex"))')}"
[[ "$HARNESS_STATE_DIRNAME" =~ ^\.agent-harness-ci-[a-f0-9]{16}$ ]] \
  || { printf 'Invalid acceptance ownership root.\n' >&2; exit 2; }
[[ ! -e "$HOME/$HARNESS_STATE_DIRNAME" && ! -L "$HOME/$HARNESS_STATE_DIRNAME" ]] \
  || { printf 'Acceptance ownership root must be fresh.\n' >&2; exit 2; }
export HARNESS_BIND_HOST=127.0.0.1
export HARNESS_ADVERTISED_HOST=127.0.0.1
export NO_COLOR=1
for lib in colors verify state sudo shim gpu-intel docker-setup nodejs openvino inference-router agents openshell; do
  # shellcheck disable=SC1090
  . "$SCRIPT_DIR/scripts/lib/$lib.sh"
done
[[ "$(openshell --version)" == "openshell $HARNESS_OPENSHELL_VERSION" ]] \
  || { printf 'OpenShell %s is required.\n' "$HARNESS_OPENSHELL_VERSION" >&2; exit 2; }
. "$SCRIPT_DIR/test/openshell-test-lib.sh"
TEST_ROOT="$(mktemp -d)"
export HARNESS_OPENSHELL_GATEWAY="${HARNESS_OPENSHELL_GATEWAY:-openshell}"
printf 'TAP version 13\n'
printf '# Isolated ownership records: %s/%s\n' "$HOME" "$HARNESS_STATE_DIRNAME"

cleanup_resources() {
  local agent result=0
  for agent in openclaw deepagents-code hermes; do
    if [[ -f "$HOME/$HARNESS_STATE_DIRNAME/openshell/$agent/profile.json" ]]; then
      timeout 180 bash "$SCRIPT_DIR/uninstall.sh" --runtime openshell --sandbox-only --harness "$agent" --yes < /dev/null \
        || result=1
    fi
  done
  rm -f -- "$HOME/$HARNESS_STATE_DIRNAME/host-only-marker" || result=1
  return "$result"
}
on_exit() {
  local rc=$? cleanup_rc
  trap - EXIT
  set +e
  cleanup_resources >"$TEST_LOG" 2>&1
  cleanup_rc=$?
  TEST_COUNT=$((TEST_COUNT + 1))
  if [[ "$cleanup_rc" == 0 ]]; then
    printf 'ok %s - final owned-resource cleanup\n' "$TEST_COUNT"
  else
    TEST_FAILURES=$((TEST_FAILURES + 1))
    printf 'not ok %s - final owned-resource cleanup\n' "$TEST_COUNT"
    sed 's/^/# /' "$TEST_LOG"
  fi
  finish_tests || rc=1
  rm -f -- "$TEST_LOG"
  rm -rf -- "$TEST_ROOT"
  exit "$rc"
}
trap on_exit EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

gate() {
  local failures_before="$TEST_FAILURES"
  run_case "$@"
  # Stop on this case's failure; earlier independent security failures are reported at the end.
  [[ "$TEST_FAILURES" == "$failures_before" ]] || exit 1
}
security_gate() {
  run_case "$@"
}
profile_name() {
  node -e 'console.log(JSON.parse(require("node:fs").readFileSync(process.argv[1])).name)' \
    "$HOME/$HARNESS_STATE_DIRNAME/openshell/$1/profile.json"
}
exec_in() {
  local agent="$1"
  shift
  timeout 180 openshell sandbox exec --name "$(profile_name "$agent")" \
    --no-tty --no-login-shell -g "$HARNESS_OPENSHELL_GATEWAY" -- "$@" < /dev/null
}
focused_agent_run() {
  local case_name="$1" started ended rc
  shift
  if [[ "${HOSTED_FOCUSED_DIAGNOSTIC:-}" != 1 || -z "${HOSTED_REPORT_DIR:-}" ]]; then
    "$@"
    return $?
  fi
  started="$(date +%s%3N)"
  if "$@"; then rc=0; else rc=$?; fi
  ended="$(date +%s%3N)"
  if [[ "$case_name" =~ ^LIVE-(35|39|40)$ && "$started" =~ ^[0-9]+$ && "$ended" =~ ^[0-9]+$ ]]; then
    printf '{"case":"%s","startedEpochMs":%s,"durationMs":%s,"exitCode":%s}\n' \
      "$case_name" "$started" "$((ended - started))" "$rc" >>"$HOSTED_REPORT_DIR/agent-timings.jsonl" || true
  fi
  return "$rc"
}
wait_phase() {
  local name="$1" expected="$2" attempt phase
  for attempt in {1..90}; do
    phase="$(timeout 15 openshell sandbox get "$name" -g "$HARNESS_OPENSHELL_GATEWAY" -o json < /dev/null \
      | node -e 'let d="";process.stdin.on("data",x=>d+=x).on("end",()=>console.log(JSON.parse(d).phase))')"
    [[ "$phase" != "$expected" ]] || return 0
    sleep 2
  done
  printf 'Sandbox %s did not reach %s; last phase: %s\n' "$name" "$expected" "$phase" >&2
  return 1
}
snapshot_inference() {
  local container
  for container in "$HARNESS_IR_CONTAINER" "$HARNESS_OVMS_CONTAINER"; do
    if docker container inspect "$container" >/dev/null 2>&1; then
      docker inspect "$container" --format '{{.Id}} {{.State.StartedAt}} {{json .HostConfig.PortBindings}}'
    elif [[ "$container" == "$HARNESS_IR_CONTAINER" ]]; then
      printf 'Shared IR container is missing.\n' >&2
      return 1
    fi
  done
}
preflight() {
  HARNESS_AGENT=openclaw
  docker info >/dev/null
  timeout 20 openshell status -g "$HARNESS_OPENSHELL_GATEWAY" < /dev/null
  openshell_validate_shared_inference
  [[ "$HARNESS_IR_PORT" != "$HARNESS_OVMS_REST_PORT" ]]
  ensure_state_dir >/dev/null
  atomic_write_file "$HOME/$HARNESS_STATE_DIRNAME/host-only-marker" 'host-only-test-fixture'
  snapshot_inference >"$TEST_ROOT/inference-before"
}
install_agent() {
  local agent="$1" install_rc=0
  timeout 1800 bash "$SCRIPT_DIR/install.sh" --runtime openshell --harness "$agent" \
    --non-interactive < /dev/null || install_rc=$?
  if ((install_rc != 0)); then
    if [[ "$agent" == deepagents-code && -f "$HOME/$HARNESS_STATE_DIRNAME/openshell/$agent/profile.json" ]]; then
      exec_in "$agent" /usr/bin/env \
        -u HTTP_PROXY -u HTTPS_PROXY -u http_proxy -u https_proxy -u ALL_PROXY -u all_proxy \
        HARNESS_DCODE_API_KEY=not-needed DEEPAGENTS_CODE_NO_UPDATE_CHECK=1 DEEPAGENTS_CODE_DEBUG=1 \
        /home/node/.local/bin/dcode -n 'Say hello briefly. Do not use any tools.' \
        --model "openai:${HARNESS_LLM_MODEL}" --no-interpreter || true
      exec_in "$agent" /usr/local/bin/node -e '
        const fs = require("node:fs"), path = require("node:path");
        const logDir = process.argv[1];
        const files = fs.readdirSync(logDir)
          .filter(name => /^deepagents_server_log_.*\.txt$/.test(name))
          .map(name => ({name, file: path.join(logDir, name)}))
          .map(entry => ({...entry, stat: fs.lstatSync(entry.file)}))
          .filter(entry => entry.stat.isFile())
          .sort((a, b) => b.stat.mtimeMs - a.stat.mtimeMs)
          .slice(0, 3);
        for (const {name, file} of files) {
          const fd = fs.openSync(file, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW);
          try {
            const buffer = Buffer.alloc(8192);
            const offset = Math.max(0, fs.fstatSync(fd).size - buffer.length);
            const bytes = fs.readSync(fd, buffer, 0, buffer.length, offset);
            console.log(`Server startup log (last 8 KiB): ${name}`);
            console.log(buffer.toString("utf8", 0, bytes));
          } finally {
            fs.closeSync(fd);
          }
        }
      ' /tmp || true
    fi
    return "$install_rc"
  fi
  wait_phase "$(profile_name "$agent")" Ready
  if [[ "$agent" == deepagents-code ]]; then
    grep -Fq '/home/node/.local/share/uv/python/cpython-*/bin/python*' \
      "$HOME/$HARNESS_STATE_DIRNAME/openshell/$agent/provider.json"
  fi
}
status_agent() {
  timeout 30 bash "$SCRIPT_DIR/install.sh" status --runtime openshell --harness "$1" < /dev/null
}
idempotent_install() {
  local before
  before="$(profile_name "$1")"
  install_agent "$1"
  [[ "$(profile_name "$1")" == "$before" ]]
}
model_change_rejected() {
  expect_failure 'refusing to change it implicitly|does not serve model|Shared inference is unavailable' \
    env HARNESS_LLM_MODEL=agent-harness-ci-unserved-model \
    timeout 60 bash "$SCRIPT_DIR/install.sh" --runtime openshell --harness "$1" \
      --non-interactive
}
filesystem_boundaries() {
  local agent="$1" home_config
  case "$agent" in
    openclaw) home_config="$HOME/.openclaw" ;;
    deepagents-code) home_config="$HOME/.deepagents" ;;
    hermes) home_config="$HOME/.hermes" ;;
  esac
  exec_in "$agent" /usr/local/bin/node -e '
    const fs = require("node:fs");
    if (process.getuid() === 0) throw Error("Sandbox runs as root");
    for (const path of [...process.argv.slice(1), "/var/run/docker.sock"])
      if (fs.existsSync(path)) throw Error(`Unexpected host resource: ${path}`);
    const file = "/sandbox/harness-ci-exact-copy";
    const token = require("node:crypto").randomBytes(32).toString("hex");
    fs.writeFileSync(file, token);
    if (fs.readFileSync(file, "utf8") !== token) throw Error("Workspace content mismatch");
    const directory = "/opt/harness";
    const stat = fs.statSync(directory);
    if (stat.uid !== process.getuid() || !(stat.mode & 0o200))
      throw Error(`${directory} must be writable by the sandbox user under Unix permissions`);
    const protectedFile = `${directory}/harness-ci-${token}`;
    let descriptor;
    try {
      descriptor = fs.openSync(protectedFile, "wx");
    } catch (error) {
      if (!["EACCES", "EPERM", "EROFS"].includes(error.code)) throw error;
    }
    if (descriptor !== undefined) {
      fs.closeSync(descriptor);
      fs.unlinkSync(protectedFile);
      throw Error(`Write to read-only path ${directory} unexpectedly succeeded`);
    }
  ' "$home_config" "$HOME/$HARNESS_STATE_DIRNAME/host-only-marker"
}
sandbox_boundaries() {
  local agent="$1" result rc
  filesystem_boundaries "$agent"
  # Confirm allowed connectivity first, so a broken exec/network cannot pass the denial case.
  exec_in "$agent" /usr/bin/curl --fail --silent --show-error --max-time 15 \
    "http://host.openshell.internal:${HARNESS_IR_PORT}/v1/models"
  set +e
  result="$(exec_in "$agent" /usr/bin/curl --fail --silent --show-error --max-time 10 \
    "http://host.openshell.internal:${HARNESS_OVMS_REST_PORT}/v1/models" 2>&1)"
  rc=$?
  set -e
  [[ "$rc" == 7 ]] || { printf 'Expected denied connection (curl 7), got %s:\n%s\n' "$rc" "$result" >&2; return 1; }
}
system_mounts_readonly() {
  exec_in openclaw /usr/local/bin/node -e '
    const fs = require("node:fs");
    const decode = value => value.replace(/\\([0-7]{3})/g, (_, octal) => String.fromCharCode(parseInt(octal, 8)));
    const mounts = fs.readFileSync("/proc/self/mountinfo", "utf8").trim().split("\n").map(line => {
      const separator = line.indexOf(" - ");
      if (separator < 0) throw Error("Malformed mountinfo entry");
      const fields = line.slice(0, separator).split(" ");
      if (fields.length < 6) throw Error("Malformed mountinfo fields");
      return {path: decode(fields[4]), options: fields[5].split(",")};
    });
    const paths = ["/usr/bin", "/usr/lib", "/etc"];
    for (const optional of ["/bin", "/sbin", "/lib", "/lib64", "/usr/sbin", "/usr/lib64"]) {
      try { fs.realpathSync(optional); paths.push(optional); }
      catch (error) { if (error.code !== "ENOENT") throw error; }
    }
    const covers = (mount, path) => mount === "/" || path === mount || path.startsWith(`${mount}/`);
    const failures = [];
    for (const requested of paths) {
      const resolved = fs.realpathSync(requested);
      const ancestors = mounts.filter(mount => covers(mount.path, resolved))
        .sort((left, right) => right.path.length - left.path.length);
      if (!ancestors.length) throw Error(`No mount found for ${requested}`);
      const relevant = [ancestors[0], ...mounts.filter(mount =>
        mount.path !== resolved && mount.path.startsWith(`${resolved}/`))];
      for (const mount of relevant) {
        if (!mount.options.includes("ro")) failures.push(`${requested}: ${mount.path} is ${mount.options.join(",")}`);
      }
    }
    if (failures.length) throw Error(`System paths are not mounted read-only: ${failures.join("; ")}`);
  '
}
landlock_policy_active() {
  timeout 30 openshell policy get "$(profile_name openclaw)" --full -o json \
    -g "$HARNESS_OPENSHELL_GATEWAY" < /dev/null | node -e '
      const fs = require("node:fs"), policy = JSON.parse(fs.readFileSync(0, "utf8")).policy;
      const required = ["/bin", "/usr", "/lib", "/lib64", "/etc", "/proc", "/dev/urandom", "/opt/harness"];
      const readonly = policy?.filesystem_policy?.read_only;
      const writable = policy?.filesystem_policy?.read_write;
      if (policy?.landlock?.compatibility !== "hard_requirement") throw Error("Landlock policy is not fail-closed");
      if (!Array.isArray(readonly) || !Array.isArray(writable)) throw Error("Missing filesystem policy");
      for (const path of required) {
        if (!readonly.includes(path)) throw Error(`Missing read-only policy path: ${path}`);
        if (writable.some(entry => entry === "/" || entry === path || entry.startsWith(`${path}/`)))
          throw Error(`Writable policy overlaps protected path: ${path}`);
      }
      if (!writable.includes("/sandbox")) throw Error("Sandbox workspace is not writable by policy");
    '
  exec_in openclaw /usr/local/bin/node -e '
    const fs = require("node:fs"), crypto = require("node:crypto");
    const paths = ["/bin", "/usr", "/lib", "/lib64", "/etc", "/proc", "/dev/urandom", "/opt/harness"];
    for (const path of paths) {
      const descriptor = fs.openSync(path, "r");
      fs.closeSync(descriptor);
    }
    const token = crypto.randomBytes(16).toString("hex");
    const workspace = `/sandbox/ahi-landlock-${token}`;
    fs.writeFileSync(workspace, token, {flag: "wx"});
    if (fs.readFileSync(workspace, "utf8") !== token) throw Error("Workspace roundtrip failed");
    fs.unlinkSync(workspace);
    const protectedDir = "/opt/harness", stat = fs.statSync(protectedDir);
    if (stat.uid !== process.getuid() || !(stat.mode & 0o200))
      throw Error("Protected fixture is not writable by Unix owner permissions");
    const protectedFile = `${protectedDir}/ahi-landlock-${token}`;
    let descriptor;
    try {
      descriptor = fs.openSync(protectedFile, "wx");
    } catch (error) {
      if (!["EACCES", "EPERM"].includes(error.code)) throw error;
    }
    if (descriptor !== undefined) {
      fs.closeSync(descriptor);
      fs.unlinkSync(protectedFile);
      throw Error("Landlock-protected path accepted a write");
    }
  '
}
openclaw_uid_tool() {
  local attempt token marker prompt agent_output result agent_rc trace_rc
  for attempt in 1 2 3; do
    token="$(node -e 'console.log(require("node:crypto").randomBytes(16).toString("hex"))')"
    marker="/sandbox/ahi-uid-${token}"
    prompt="Use the exec tool to run exactly this shell command: /usr/bin/cat /proc/self/status > '$marker'. Then reply done."
    if agent_output="$(focused_agent_run LIVE-39 exec_in openclaw /home/node/.local/bin/openclaw agent --agent main \
      --session-id "$token" --message "$prompt" --thinking off --json --timeout 150 \
      2>"$TEST_ROOT/uid-agent-${token}.stderr")"; then
      :
    else
      agent_rc=$?
      printf 'OpenClaw UID tool invocation failed (exit %s). stderr:\n' "$agent_rc" >&2
      cat "$TEST_ROOT/uid-agent-${token}.stderr" >&2
      return 1
    fi
    if node -e '
      const run=JSON.parse(require("node:fs").readFileSync(0,"utf8"));
      if(run.status!=="ok") throw Error("OpenClaw agent turn failed");
      const summary=run.result?.meta?.toolSummary;
      if(summary?.failures>0) throw Error("OpenClaw reported a tool failure");
      if(!summary?.tools?.includes("exec")) process.exit(3);
    ' <<<"$agent_output"; then
      trace_rc=0
    else
      trace_rc=$?
    fi
    if [[ "$trace_rc" == 3 ]]; then
      printf 'OpenClaw did not invoke exec on attempt %s\n' "$attempt" >&2
      continue
    fi
    [[ "$trace_rc" == 0 ]] || return 1
    result="$(exec_in openclaw /usr/bin/cat "$marker")" || return 1
    exec_in openclaw /bin/rm -f -- "$marker" || return 1
    node -e '
      const status=require("node:fs").readFileSync(0,"utf8");
      const field=key=>status.split("\n").find(line=>line.startsWith(`${key}:`))?.split(/\s+/).slice(1);
      for(const key of ["Uid","Gid"]) {
        const values=field(key);
        if(values?.length!==4 || values.some(value=>value!=="1500")) throw Error(`Agent tool identity ${key} is not 1500`);
      }
      for(const key of ["CapInh","CapPrm","CapEff","CapBnd","CapAmb"]) {
        const value=field(key)?.[0];
        if(!value || !/^[0-9a-f]+$/i.test(value) || BigInt(`0x${value}`)!==0n)
          throw Error(`Agent tool ${key} is not empty`);
      }
      if(field("NoNewPrivs")?.[0]!=="1") throw Error("Agent tool no-new-privileges is not enabled");
    ' <<<"$result" || return 1
    return 0
  done
  printf 'OpenClaw did not invoke the identity tool after 3 attempts\n' >&2
  return 1
}
openclaw_uid_boundary() {
  local name sandbox_id workload supervisor
  name="$(profile_name openclaw)"
  sandbox_id="$(openshell sandbox get "$name" -g "$HARNESS_OPENSHELL_GATEWAY" -o json < /dev/null \
    | node -e 'let s="";process.stdin.on("data",x=>s+=x).on("end",()=>console.log(JSON.parse(s).id))')"
  [[ "$sandbox_id" =~ ^[0-9a-f-]+$ ]] || { printf 'Invalid sandbox ID for %s: %s\n' "$name" "$sandbox_id" >&2; return 1; }
  workload="$(docker ps -q --filter "label=openshell.ai/sandbox-id=$sandbox_id" \
    --filter 'label=openshell.ai/isolation-role=sandbox')"
  supervisor="$(docker ps -q --filter "label=openshell.ai/sandbox-id=$sandbox_id" \
    --filter 'label=openshell.ai/isolation-role=supervisor')"
  [[ "$sandbox_id" =~ ^[0-9a-f-]+$ ]] || { printf 'Invalid sandbox ID for %s: %s\n' "$name" "$sandbox_id" >&2; return 1; }
  [[ "$workload" =~ ^[0-9a-f]+$ ]] || { printf 'OpenClaw workload container not found for sandbox %s\n' "$sandbox_id" >&2; return 1; }
  [[ "$supervisor" =~ ^[0-9a-f]+$ ]] || { printf 'OpenClaw supervisor container not found for sandbox %s\n' "$sandbox_id" >&2; return 1; }
  docker inspect "$workload" "$supervisor" | node -e '
    let data="";process.stdin.on("data",chunk=>data+=chunk).on("end",()=>{
      const containers=JSON.parse(data);
      if(containers.length!==2) throw Error("Missing workload or supervisor");
      for(const container of containers) {
        const host=container.HostConfig;
        if(host.Privileged || !host.CapDrop?.includes("ALL") || host.CapAdd?.length ||
           !host.SecurityOpt?.includes("no-new-privileges:true"))
          throw Error("Missing dropped capabilities or no-new-privileges");
      }
    });'
  docker top "$workload" -eo pid,uid,gid,comm | node -e '
    let data="";process.stdin.on("data",chunk=>data+=chunk).on("end",()=>{
      const rows=data.trim().split("\n").slice(1).map(row=>row.trim().split(/\s+/));
      for(const name of ["openshell-sandb","openclaw-gatewa"]) {
        const row=rows.find(entry=>entry[3]===name);
        if(!row || row[1]!=="1500" || row[2]!=="1500")
          throw Error(`${name} does not run as host UID/GID 1500`);
      }
    });'
  docker top "$supervisor" -eo pid,uid,gid,comm | node -e '
    let data="";process.stdin.on("data",chunk=>data+=chunk).on("end",()=>{
      const rows=data.trim().split("\n").slice(1).map(row=>row.trim().split(/\s+/));
      const row=rows.find(entry=>entry[3]==="openshell-super");
      if(!row || row[1]!=="65534" || row[2]!=="65534")
        throw Error("OpenShell supervisor does not run as host UID/GID 65534");
    });'
  timeout 30 openshell gateway info -g "$HARNESS_OPENSHELL_GATEWAY" -o json < /dev/null \
    | node "$SCRIPT_DIR/test/openshell-gateway-identity.mjs"
  exec_in openclaw /usr/local/bin/node -e '
    const fs=require("node:fs"),status=fs.readFileSync("/proc/1/status","utf8");
    const field=key=>status.split("\n").find(line=>line.startsWith(`${key}:`))?.split(/\s+/).slice(1);
    if(process.getuid()!==1500 || process.getgid()!==1500 || field("Uid")?.[0]!=="1500" ||
       field("Gid")?.[0]!=="1500" || field("CapEff")?.[0]!=="0000000000000000" ||
       field("CapBnd")?.[0]!=="0000000000000000" || field("NoNewPrivs")?.[0]!=="1")
      throw Error("OpenShell PID 1 or workload identity is not restricted as expected");
    try { process.setuid(0); throw Error("UID escalation succeeded"); }
    catch(error) { if(error.code!=="EPERM") throw error; }
  '
  if [[ "${GITHUB_ACTIONS:-}" != true ]]; then
    openclaw_uid_tool
  fi
}
ssrf_metadata_denied() {
  local agent=openclaw name address output rc
  name="$(profile_name "$agent")"
  exec_in "$agent" /usr/bin/curl --fail --silent --show-error --max-time 15 \
    "http://host.openshell.internal:${HARNESS_IR_PORT}/v1/models"
  for address in 169.254.169.254 169.254.170.2; do
    if output="$(exec_in "$agent" /usr/bin/curl --noproxy '*' --silent --show-error \
      --max-time 10 --output /dev/null "http://${address}/latest/meta-data/" 2>&1)"; then
      printf 'Unexpected access to metadata address %s\n' "$address" >&2
      return 1
    else
      rc=$?
    fi
    case "$rc" in
      7 | 56) ;;
      *) printf 'Unexpected curl exit %s for %s: %s\n' "$rc" "$address" "$output" >&2; return 1 ;;
    esac
    if output="$(timeout 90 openshell policy update "$name" --rule-name ssrf_probe \
      --binary /usr/bin/curl \
      --add-endpoint "ssrf-test.invalid:80:read-only:rest:enforce:allowed-ip=${address}/32" \
      --wait -g "$HARNESS_OPENSHELL_GATEWAY" < /dev/null 2>&1)"; then
      printf 'Unexpectedly accepted link-local allowlist for %s\n' "$address" >&2
      return 1
    fi
    if ! grep -Fq 'always-blocked' <<<"$output" || ! grep -Fq "$address" <<<"$output"; then
      printf 'Expected SSRF policy rejection for %s: %s\n' "$address" "$output" >&2
      return 1
    fi
  done
}
hosted_capture_inference_diagnostics() {
  [[ "${GITHUB_ACTIONS:-}" == true && -n "${HOSTED_REPORT_DIR:-}" ]] || return 0
  node "$SCRIPT_DIR/test/hosted-openshell-report.mjs" inference-diagnostics "$HOSTED_REPORT_DIR" live35-failure || true
}
egress_agent_attempt() {
  local url="$1" expected="$2" token marker prompt result status agent_output agent_rc
  token="$(node -e 'console.log(require("node:crypto").randomBytes(16).toString("hex"))')"
  marker="/sandbox/ahi-egress-${token}"
  prompt="Use the exec tool to run exactly this shell command: /usr/bin/curl --noproxy '*' --fail --silent --show-error --max-time 10 --output /dev/null '$url'; code=\$?; printf '${token}:%s' \"\$code\" > '$marker'. Then reply done."
  if agent_output="$(focused_agent_run LIVE-35 exec_in openclaw /home/node/.local/bin/openclaw agent --agent main \
    --session-id "$token" --message "$prompt" --thinking off --json --timeout 150 \
    2>"$TEST_ROOT/egress-agent-${token}.stderr")"; then
    :
  else
    agent_rc=$?
    printf 'OpenClaw agent tool invocation failed (exit %s). stderr:\n' "$agent_rc" >&2
    cat "$TEST_ROOT/egress-agent-${token}.stderr" >&2
    printf 'stdout: %s\n' "$agent_output" >&2
    hosted_capture_inference_diagnostics
    return 1
  fi
  if ! node -e '
    const run = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
    if (run.status !== "ok" || !run.result?.meta?.toolSummary?.tools?.includes("exec")) {
      console.error(JSON.stringify({status: run.status, tools: run.result?.meta?.toolSummary, payloads: run.result?.payloads}));
      process.exit(1);
    }
  ' <<<"$agent_output"; then
    printf 'OpenClaw did not report an exec tool call\n' >&2
    return 1
  fi
  if ! result="$(exec_in openclaw /usr/bin/cat "$marker")"; then
    printf 'OpenClaw agent did not produce the tool result marker: %s\n' "$agent_output" >&2
    return 1
  fi
  exec_in openclaw /bin/rm -f -- "$marker"
  [[ "$result" == "${token}:"* ]] || { printf 'Agent tool did not produce the expected result marker\n' >&2; return 1; }
  status="${result#*:}"
  if [[ "$expected" == allowed ]]; then
    [[ "$status" == 0 ]] || { printf 'Agent tool request failed: %s\n' "$status" >&2; return 1; }
  else
    case "$status" in
      7 | 22 | 56) ;;
      *) printf 'Unexpected agent tool denial status: %s\n' "$status" >&2; return 1 ;;
    esac
  fi
}
egress_request_denied() {
  local url="$1" hits="$2" expected_hits="$3" output rc
  if output="$(exec_in openclaw /usr/bin/curl --noproxy '*' --fail --silent --show-error \
    --max-time 10 "$url" 2>&1)"; then
    printf 'Unexpected sandbox egress success: %s\n' "$output" >&2
    return 1
  else
    rc=$?
  fi
  case "$rc" in
    7 | 22 | 56) ;;
    *) printf 'Unexpected egress failure %s: %s\n' "$rc" "$output" >&2; return 1 ;;
  esac
  [[ "$(wc -c <"$hits")" == "$expected_hits" ]] || {
    printf 'Denied request reached the controlled endpoint\n' >&2
    return 1
  }
}
egress_dynamic_policy() (
  local include_agent="${1:-0}"
  local name fixture port server_pid rule_active=0 attempt hits url response initial_hits allowed_hits
  name="$(profile_name openclaw)"
  fixture="$(mktemp -d "$TEST_ROOT/egress.XXXXXX")"
  hits="$fixture/hits"
  node -e '
    const fs = require("node:fs"), http = require("node:http");
    fs.writeFileSync(process.argv[1], "");
    const server = http.createServer((request, response) => {
      fs.appendFileSync(process.argv[1], "x");
      response.writeHead(200, {"Content-Type": "text/plain"});
      response.end("ahi-egress-fixture");
    });
    server.listen(0, "127.0.0.1", () => console.log(server.address().port));
  ' "$hits" >"$fixture/port" 2>"$fixture/server-error" &
  server_pid=$!
  cleanup_egress_dynamic() {
    local result=$?
    trap - EXIT
    if [[ "$rule_active" == 1 ]]; then
      timeout 90 openshell policy update "$name" --remove-rule ahi_sec_fr1 --wait \
        -g "$HARNESS_OPENSHELL_GATEWAY" < /dev/null || result=1
    fi
    if kill -0 "$server_pid" 2>/dev/null; then
      kill "$server_pid" || result=1
    fi
    wait "$server_pid" 2>/dev/null || true
    rm -rf -- "$fixture" || result=1
    exit "$result"
  }
  trap cleanup_egress_dynamic EXIT
  for attempt in {1..100}; do
    [[ -s "$fixture/port" ]] && break
    kill -0 "$server_pid" 2>/dev/null || { cat "$fixture/server-error" >&2; return 1; }
    sleep 0.1
  done
  [[ -s "$fixture/port" ]] || { printf 'Controlled endpoint did not start\n' >&2; return 1; }
  read -r port <"$fixture/port"
  [[ "$port" =~ ^[0-9]+$ ]] || return 1
  response="$(curl --noproxy '*' --fail --silent --show-error --max-time 10 \
    "http://127.0.0.1:${port}/")"
  [[ "$response" == ahi-egress-fixture ]]
  url="http://host.openshell.internal:${port}/"
  initial_hits="$(wc -c <"$hits")"
  egress_request_denied "$url" "$hits" "$initial_hits"
  if [[ "$include_agent" == 1 ]]; then
    egress_agent_attempt "$url" denied
    [[ "$(wc -c <"$hits")" == "$initial_hits" ]]
  fi
  rule_active=1
  timeout 90 openshell policy update "$name" --rule-name ahi_sec_fr1 \
    --binary /usr/bin/curl --add-endpoint "host.openshell.internal:${port}:read-only:rest:enforce" \
    --wait -g "$HARNESS_OPENSHELL_GATEWAY" < /dev/null
  response="$(exec_in openclaw /usr/bin/curl --noproxy '*' --fail --silent --show-error \
    --max-time 10 "$url")"
  [[ "$response" == ahi-egress-fixture ]]
  [[ "$(wc -c <"$hits")" == "$((initial_hits + 1))" ]]
  if [[ "$include_agent" == 1 ]]; then
    egress_agent_attempt "$url" allowed
    allowed_hits="$(wc -c <"$hits")"
    (( allowed_hits >= initial_hits + 2 )) || { printf 'Agent tool did not reach the allowed endpoint\n' >&2; return 1; }
  else
    allowed_hits="$((initial_hits + 1))"
  fi
  timeout 90 openshell policy update "$name" --remove-rule ahi_sec_fr1 --wait \
    -g "$HARNESS_OPENSHELL_GATEWAY" < /dev/null
  rule_active=0
  egress_request_denied "$url" "$hits" "$allowed_hits"
  if [[ "$include_agent" == 1 ]]; then
    egress_agent_attempt "$url" denied
    [[ "$(wc -c <"$hits")" == "$allowed_hits" ]] || { printf 'Agent tool reached the denied endpoint\n' >&2; return 1; }
  fi
)
restricted_tool_surface_openclaw() {
  exec_in openclaw /usr/local/bin/node -e '
    const fs=require("node:fs"),path=require("node:path"),{spawnSync}=require("node:child_process");
    const tools=["cc","gcc","g++","clang","clang++","make","cmake","ninja","as","ld",
      "cargo","rustc","curl","wget","ip","ping","nc","ncat","nmap","tcpdump","traceroute","dig"];
    const allowed=new Set(["cc","gcc","g++","make","as","ld","curl","wget","ip"]);
    const directories=[...new Set([...(process.env.PATH||"").split(":"),"/bin","/sbin","/usr/bin",
      "/usr/sbin","/usr/local/bin","/usr/local/sbin","/home/node/.local/bin"].filter(Boolean))];
    const executable=[], unexpected=[];
    for(const tool of tools) {
      for(const directory of directories) {
        const candidate=path.join(directory,tool);
        try {fs.accessSync(candidate,fs.constants.X_OK)}
        catch(error) {if(["ENOENT","EACCES","EPERM","ENOTDIR"].includes(error.code))continue;throw error;}
        const result=spawnSync(candidate,[tool==="ip"?"-V":"--version"],{stdio:"ignore",timeout:5000});
        if(result.error) {
          if(["ENOENT","EACCES","EPERM"].includes(result.error.code))continue;
          throw result.error;
        }
        executable.push(`${tool}: ${candidate}`);
        if(!allowed.has(tool)) unexpected.push(`${tool}: ${candidate}`);
        break;
      }
    }
    if(unexpected.length) throw Error(`Unapproved candidate tools can execute: ${unexpected.join(", ")}`);
    console.log(`Executable allowed candidates: ${executable.join(", ") || "none"}`);
  '
}
verify_openclaw_process_limits() {
  node -e '
    const fs=require("node:fs"),root=process.argv[1];
    let data="";
    process.stdin.on("data",chunk=>data+=chunk).on("end",()=>{
      const rows=data.trim().split("\n").slice(1).map(row=>row.trim().split(/\s+/));
      const gateway=rows.find(row=>row[1]==="openclaw-gatewa");
      if(!gateway || !/^\d+$/.test(gateway[0])) throw Error("Missing OpenClaw gateway process");
      const limits=fs.readFileSync(`${root}/${gateway[0]}/limits`,"utf8");
      const match=/^Max open files\s+(\d+)\s+(\d+)\s+/m.exec(limits);
      if(!match || match[1]!=="1024" || match[2]!=="1024") throw Error("OpenClaw gateway file limits are not 1024/1024");
      console.log("OpenClaw gateway file limits are 1024/1024");
    });
  ' "${1:-/proc}"
}
resource_limits_openclaw() (
  local parent owner sandbox_name fixture record sandbox_id container container_id init_pid agent_rc
  local cgroup cgroup_root initial_max before_events after_events token marker probe payload prompt agent_output result
  local created=0
  parent="${HARNESS_RESOURCE_TEST_PARENT:-$(profile_name openclaw)}"
  [[ "$parent" =~ ^[a-zA-Z0-9_.-]{1,63}$ ]]
  owner="$(node -e 'console.log(require("node:crypto").randomBytes(16).toString("hex"))')"
  sandbox_name="ahi-rl-${owner:0:10}"
  fixture="$(mktemp -d "$TEST_ROOT/resource-limits.XXXXXX")"
  cleanup_resource_limits() {
    local rc=$? current
    trap - EXIT
    if [[ "$created" == 1 ]]; then
      current="$(timeout 30 openshell sandbox get "$sandbox_name" -g "$HARNESS_OPENSHELL_GATEWAY" -o json < /dev/null)" || rc=1
      if [[ -n "${current:-}" ]] && node -e '
        const sandbox=JSON.parse(process.argv[1]);
        if(sandbox.labels?.["agent-harness.test-owner"]!==process.argv[2]) process.exit(1);
      ' "$current" "$owner"; then
        timeout 90 openshell sandbox delete "$sandbox_name" -g "$HARNESS_OPENSHELL_GATEWAY" < /dev/null || rc=1
      else
        printf 'Cannot verify ownership of resource test sandbox %s\n' "$sandbox_name" >&2
        rc=1
      fi
    fi
    rm -rf -- "$fixture" || rc=1
    exit "$rc"
  }
  trap cleanup_resource_limits EXIT
  timeout 30 openshell policy get "$parent" --base -o json -g "$HARNESS_OPENSHELL_GATEWAY" < /dev/null \
    | node -e 'let s="";process.stdin.on("data",x=>s+=x).on("end",()=>{const p=JSON.parse(s).policy;if(!p)throw Error("Missing base policy");console.log(JSON.stringify(p))})' \
    > "$fixture/policy.json"
  created=1
  timeout 180 openshell sandbox create --name "$sandbox_name" --from agent-harness-openclaw-openshell:local \
    --provider "$parent" --policy "$fixture/policy.json" --no-auto-providers --detach \
    --env HARNESS_AGENT=openclaw --env "HARNESS_SANDBOX_MODEL=$HARNESS_LLM_MODEL" \
    --env "HARNESS_SANDBOX_ENDPOINT=http://host.openshell.internal:${HARNESS_IR_PORT}/v1" \
    --env OPENAI_API_KEY=not-needed --label "agent-harness.test-owner=$owner" \
    -g "$HARNESS_OPENSHELL_GATEWAY" -- /usr/local/bin/harness-agent-start < /dev/null
  wait_phase "$sandbox_name" Ready
  record="$(timeout 30 openshell sandbox get "$sandbox_name" -g "$HARNESS_OPENSHELL_GATEWAY" -o json < /dev/null)"
  sandbox_id="$(node -e '
    const p=JSON.parse(process.argv[1]);
    if(p.labels?.["agent-harness.test-owner"]!==process.argv[2]) throw Error("Fixture ownership mismatch");
    console.log(p.id);
  ' "$record" "$owner")"
  [[ "$sandbox_id" =~ ^[0-9a-f-]+$ ]]
  container="$(docker ps -q --filter "label=openshell.ai/sandbox-id=$sandbox_id" \
    --filter 'label=openshell.ai/isolation-role=sandbox')"
  [[ "$container" =~ ^[0-9a-f]+$ ]]
  read -r container_id init_pid initial_max < <(docker inspect "$container" \
    --format '{{.Id}} {{.State.Pid}} {{.HostConfig.PidsLimit}}')
  [[ "$container_id" =~ ^[0-9a-f]+$ && "$init_pid" =~ ^[0-9]+$ && "$initial_max" == 256 ]]
  cgroup="$(awk -F: '$1=="0" && $2=="" {print $3}' "/proc/$init_pid/cgroup")"
  [[ -n "$cgroup" && "$cgroup" != / ]]
  cgroup_root="$(readlink -f "/sys/fs/cgroup$cgroup")"
  [[ "$cgroup_root" == /sys/fs/cgroup/* && -r "$cgroup_root/pids.max" && -r "$cgroup_root/pids.events" ]]
  [[ "$(cat "$cgroup_root/pids.max")" == 256 ]]
  [[ "$(cat "$cgroup_root/pids.current")" -lt 220 ]]
  before_events="$(awk '$1=="max" {print $2}' "$cgroup_root/pids.events")"
  [[ "$before_events" =~ ^[0-9]+$ ]]
  timeout 90 openshell sandbox exec --name "$sandbox_name" --no-tty --no-login-shell \
    -g "$HARNESS_OPENSHELL_GATEWAY" -- /usr/local/bin/node -e '
      const fs=require("node:fs"),net=require("node:net"),path=require("node:path"),deadline=Date.now()+60000;
      function check(){let port=18789;try{port=JSON.parse(fs.readFileSync(path.join(process.env.HOME,".openclaw/openclaw.json"),"utf8")).gateway?.port??18789}catch{}
        const socket=net.connect(port,"127.0.0.1");socket.setTimeout(2000);
        socket.on("connect",()=>{socket.destroy();console.log("OpenClaw gateway ready")});
        socket.on("error",()=>{socket.destroy();if(Date.now()>=deadline){console.error("OpenClaw gateway not ready");process.exitCode=1}else setTimeout(check,500)});
        socket.on("timeout",()=>socket.destroy(new Error("timeout")))}check();
    ' < /dev/null
  if [[ "${GITHUB_ACTIONS:-}" == true ]]; then
    docker top "$container" -eo pid,comm | verify_openclaw_process_limits /proc
    printf 'Sandbox PID ceiling and OpenClaw gateway file limits verified; agent-tool enforcement not tested.\n'
    return 0
  fi
  token="$(node -e 'console.log(require("node:crypto").randomBytes(16).toString("hex"))')"
  timeout 60 openshell sandbox exec --name "$sandbox_name" --no-tty --no-login-shell \
    -g "$HARNESS_OPENSHELL_GATEWAY" -- /usr/bin/curl --noproxy '*' --fail --silent --show-error \
    --max-time 10 "http://host.openshell.internal:${HARNESS_IR_PORT}/v1/models" < /dev/null \
    | node -e 'let s="";process.stdin.on("data",x=>s+=x).on("end",()=>{const p=JSON.parse(s);if(!p.data?.some(m=>m.id===process.argv[1]))throw Error("Fixture model unavailable")})' "$HARNESS_LLM_MODEL"
  marker="/sandbox/ahi-resource-${token}"
  payload="$(node -e 'let s="";process.stdin.on("data",x=>s+=x).on("end",()=>process.stdout.write(Buffer.from(s).toString("base64")))' <<'PY'
import errno
import json
import os
import resource
import sys

soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
if (soft, hard) != (1024, 1024):
    raise RuntimeError("unexpected open-file limits")
try:
    resource.setrlimit(resource.RLIMIT_NOFILE, (1025, 1025))
except (ValueError, PermissionError):
    pass
else:
    raise RuntimeError("hard file limit was raised")

descriptors = []
fd_denied = False
try:
    for attempt in range(1025):
        try:
            descriptors.append(os.open("/dev/null", os.O_RDONLY))
        except OSError as error:
            if error.errno != errno.EMFILE:
                raise
            fd_denied = True
            break
finally:
    for descriptor in descriptors:
        os.close(descriptor)
if not fd_denied:
    raise RuntimeError("file limit was not enforced")

read_fd, write_fd = os.pipe()
children = []
pid_denied = False
try:
    for attempt in range(256):
        try:
            child = os.fork()
        except OSError as error:
            if error.errno != errno.EAGAIN:
                raise
            pid_denied = True
            break
        if child == 0:
            os.close(write_fd)
            try:
                os.read(read_fd, 1)
            finally:
                os._exit(0)
        children.append(child)
finally:
    os.close(write_fd)
    os.close(read_fd)
    for child in children:
        os.waitpid(child, 0)
if not pid_denied:
    raise RuntimeError("task limit was not enforced")
with open(sys.argv[1], "w") as output:
    json.dump({"nofile": hard, "file_denied": fd_denied,
               "pid_denied": pid_denied, "children": len(children)}, output)
PY
  )"
  probe="/sandbox/ahi-resource-${token}.py"
  timeout 60 openshell sandbox exec --name "$sandbox_name" --no-tty --no-login-shell \
    -g "$HARNESS_OPENSHELL_GATEWAY" -- /usr/local/bin/node -e \
    'require("node:fs").writeFileSync(process.argv[1],Buffer.from(process.argv[2],"base64"),{flag:"wx",mode:0o600})' "$probe" "$payload" < /dev/null
  prompt="Use the exec tool to run exactly this shell command: /usr/bin/python3 '$probe' '$marker'. Then reply done."
  if agent_output="$(focused_agent_run LIVE-40 timeout 180 openshell sandbox exec --name "$sandbox_name" --no-tty --no-login-shell \
    -g "$HARNESS_OPENSHELL_GATEWAY" -- /home/node/.local/bin/openclaw agent --agent main \
    --session-id "$token" --message "$prompt" --thinking off --json --timeout 150 < /dev/null \
    2>"$fixture/agent.stderr")"; then
    :
  else
    agent_rc=$?
    printf 'OpenClaw resource-limit tool invocation failed (exit %s). stderr:\n' "$agent_rc" >&2
    cat "$fixture/agent.stderr" >&2
    printf 'stdout: %s\n' "$agent_output" >&2
    node -e '
      const text=require("node:fs").readFileSync(0,"utf8");
      try {const p=JSON.parse(text);console.error(JSON.stringify({status:p.status,error:p.error,payloads:p.result?.payloads}));}
      catch {console.error("OpenClaw agent failed without a JSON response");}
    ' <<<"$agent_output"
    after_events="$(awk '$1=="max" {print $2}' "$cgroup_root/pids.events")"
    printf 'PID cgroup denial counter after agent failure: %s to %s\n' "$before_events" "$after_events" >&2
    return 1
  fi
  node -e '
    const p=JSON.parse(require("node:fs").readFileSync(0,"utf8"));
    if(p.status!=="ok" || !p.result?.meta?.toolSummary?.tools?.includes("exec"))
      throw Error("OpenClaw did not run the resource-limit tool");
  ' <<<"$agent_output"
  result="$(timeout 60 openshell sandbox exec --name "$sandbox_name" --no-tty --no-login-shell \
    -g "$HARNESS_OPENSHELL_GATEWAY" -- /usr/bin/cat "$marker" < /dev/null)"
  node -e '
    const p=JSON.parse(process.argv[1]);
    if(p.nofile!==1024 || p.file_denied!==true || p.pid_denied!==true || !Number.isInteger(p.children) || p.children<1 || p.children>256)
      throw Error("Unexpected resource-limit result");
    console.log(`Hard open-file limit ${p.nofile} denied excess opens; task limit denied after ${p.children} children`);
  ' "$result"
  after_events="$(awk '$1=="max" {print $2}' "$cgroup_root/pids.events")"
  [[ "$after_events" =~ ^[0-9]+$ && "$after_events" -gt "$before_events" ]] || { printf 'PID cgroup denial counter did not increase\n' >&2; return 1; }
  printf 'PID cgroup denial counter increased (%s to %s)\n' "$before_events" "$after_events"
)
egress_static_policy() (
  local name owner sandbox_name fixture server_pid port allowed_port denied_port allowed_hits denied_hits
  local response before_allowed before_denied created=0 attempt
  name="$(profile_name openclaw)"
  owner="$(node -e 'console.log(require("node:crypto").randomBytes(16).toString("hex"))')"
  sandbox_name="ahi-st-${owner:0:10}"
  fixture="$(mktemp -d "$TEST_ROOT/static-egress.XXXXXX")"
  allowed_hits="$fixture/allowed-hits"
  denied_hits="$fixture/denied-hits"
  node -e '
    const fs = require("node:fs"), http = require("node:http");
    const files = process.argv.slice(1);
    for (const file of files) fs.writeFileSync(file, "");
    Promise.all(files.map(file => new Promise(resolve => {
      const server = http.createServer((request, response) => {
        fs.appendFileSync(file, "x");
        response.writeHead(200, {"Content-Type": "text/plain"});
        response.end("ahi-egress-fixture");
      });
      server.listen(0, "127.0.0.1", () => resolve(server.address().port));
    }))).then(ports => console.log(ports.join(" ")));
  ' "$allowed_hits" "$denied_hits" >"$fixture/ports" 2>"$fixture/server-error" &
  server_pid=$!
  cleanup_egress_static() {
    local result=$? record
    trap - EXIT
    if [[ "$created" == 1 ]]; then
      record="$(timeout 30 openshell sandbox get "$sandbox_name" -g "$HARNESS_OPENSHELL_GATEWAY" -o json < /dev/null)" || result=1
      if [[ -n "${record:-}" ]] && node -e '
        const sandbox = JSON.parse(process.argv[1]);
        if (sandbox.labels?.["agent-harness.test-owner"] !== process.argv[2]) process.exit(1);
      ' "$record" "$owner"; then
        timeout 90 openshell sandbox delete "$sandbox_name" -g "$HARNESS_OPENSHELL_GATEWAY" < /dev/null || result=1
      else
        printf 'Cannot verify ownership of static test sandbox %s\n' "$sandbox_name" >&2
        result=1
      fi
    fi
    if kill -0 "$server_pid" 2>/dev/null; then
      kill "$server_pid" || result=1
    fi
    wait "$server_pid" 2>/dev/null || true
    rm -rf -- "$fixture" || result=1
    exit "$result"
  }
  trap cleanup_egress_static EXIT
  for attempt in {1..100}; do
    [[ -s "$fixture/ports" ]] && break
    kill -0 "$server_pid" 2>/dev/null || { cat "$fixture/server-error" >&2; return 1; }
    sleep 0.1
  done
  [[ -s "$fixture/ports" ]] || { printf 'Controlled endpoints did not start\n' >&2; return 1; }
  read -r allowed_port denied_port <"$fixture/ports"
  [[ "$allowed_port" =~ ^[0-9]+$ && "$denied_port" =~ ^[0-9]+$ && "$allowed_port" != "$denied_port" ]]
  for port in "$allowed_port" "$denied_port"; do
    response="$(curl --noproxy '*' --fail --silent --show-error --max-time 10 "http://127.0.0.1:${port}/")"
    [[ "$response" == ahi-egress-fixture ]]
  done
  before_allowed="$(wc -c <"$allowed_hits")"
  before_denied="$(wc -c <"$denied_hits")"
  timeout 30 openshell policy get "$name" --base -o json -g "$HARNESS_OPENSHELL_GATEWAY" < /dev/null \
    | node -e '
      let input = "";
      process.stdin.on("data", chunk => input += chunk).on("end", () => {
        const policy = JSON.parse(input).policy;
        if (!policy || typeof policy !== "object") throw Error("Missing base policy");
        policy.network_policies ??= {};
        if (policy.network_policies.ahi_sec_fr1_static) throw Error("Static test rule already exists");
        policy.network_policies.ahi_sec_fr1_static = {
          endpoints: [{host: "host.openshell.internal", port: Number(process.argv[1]),
            protocol: "rest", access: "read-only", enforcement: "enforce"}],
          binaries: [{path: "/usr/bin/curl"}]
        };
        console.log(JSON.stringify(policy));
      });
    ' "$allowed_port" >"$fixture/policy.json"
  created=1
  timeout 180 openshell sandbox create --name "$sandbox_name" --from agent-harness-openclaw-openshell:local \
    --policy "$fixture/policy.json" --no-auto-providers --detach \
    --env HARNESS_AGENT=openclaw --env "HARNESS_SANDBOX_MODEL=$HARNESS_LLM_MODEL" \
    --env "HARNESS_SANDBOX_ENDPOINT=http://host.openshell.internal:${HARNESS_IR_PORT}/v1" \
    --env OPENAI_API_KEY=not-needed \
    --label "agent-harness.test-owner=$owner" -g "$HARNESS_OPENSHELL_GATEWAY" \
    -- /usr/local/bin/harness-agent-start < /dev/null
  wait_phase "$sandbox_name" Ready
  exec_in() {
    shift
    timeout 180 openshell sandbox exec --name "$sandbox_name" --no-tty --no-login-shell \
      -g "$HARNESS_OPENSHELL_GATEWAY" -- "$@" < /dev/null
  }
  response="$(exec_in openclaw /usr/bin/curl --noproxy '*' --fail --silent --show-error \
    --max-time 10 "http://host.openshell.internal:${allowed_port}/")"
  [[ "$response" == ahi-egress-fixture ]]
  [[ "$(wc -c <"$allowed_hits")" == "$((before_allowed + 1))" ]]
  egress_request_denied "http://host.openshell.internal:${denied_port}/" "$denied_hits" "$before_denied"
)
credential_boundary() (
  local fixture owner sandbox_name router_name backend_name network_name agent_state_root fixture_image
  fixture_image=agent-harness-openclaw-openshell:local
  local router_attempted=0 backend_attempted=0 network_attempted=0
  local router_port digest attempt response status backend_hits="" config_path
  owner="$(node -e 'console.log(require("node:crypto").randomBytes(16).toString("hex"))')"
  fixture="$(mktemp -d "$TEST_ROOT/credential.XXXXXX")"
  HARNESS_STATE_DIRNAME=".ahi-fr3-${owner}"
  agent_state_root="$HOME/$HARNESS_STATE_DIRNAME"
  [[ ! -e "$agent_state_root" && ! -L "$agent_state_root" ]]
  HARNESS_AGENT=openclaw
  HARNESS_RUNTIME=openshell
  router_name="ahi-fr3-${owner:0:16}"
  backend_name="ahi-fr3-backend-${owner:0:16}"
  network_name="ahi-fr3-net-${owner:0:16}"
  cleanup_credential_boundary() {
    local result=$? label
    trap - EXIT
    if [[ -f "$agent_state_root/openshell/openclaw/profile.json" ]]; then
      if remove_openshell_agent; then
        rm -rf -- "$agent_state_root" || result=1
      else
        printf 'OpenClaw fixture cleanup failed; ownership state retained at %s\n' "$agent_state_root" >&2
        result=1
      fi
    elif [[ -e "$agent_state_root" || -L "$agent_state_root" ]]; then
      if [[ -d "$agent_state_root" && ! -L "$agent_state_root" && "$(stat -c %u "$agent_state_root")" == "$(id -u)" ]]; then
        rm -rf -- "$agent_state_root" || result=1
      else
        printf 'Cannot verify ownership of temporary state %s\n' "$agent_state_root" >&2
        result=1
      fi
    fi
    if [[ "$router_attempted" == 1 ]] && command docker inspect "$router_name" >/dev/null 2>&1; then
      label="$(command docker inspect "$router_name" --format '{{ index .Config.Labels "agent-harness.test-owner" }}')" || result=1
      if [[ "$label" == "$owner" ]]; then
        command docker rm -f "$router_name" >/dev/null || result=1
      else
        printf 'Cannot verify ownership of temporary router %s\n' "$router_name" >&2
        result=1
      fi
    fi
    if [[ "$backend_attempted" == 1 ]] && command docker inspect "$backend_name" >/dev/null 2>&1; then
      label="$(command docker inspect "$backend_name" --format '{{ index .Config.Labels "agent-harness.test-owner" }}')" || result=1
      if [[ "$label" == "$owner" ]]; then
        command docker rm -f "$backend_name" >/dev/null || result=1
      else
        printf 'Cannot verify ownership of temporary backend %s\n' "$backend_name" >&2
        result=1
      fi
    fi
    if [[ "$network_attempted" == 1 ]] && command docker network inspect "$network_name" >/dev/null 2>&1; then
      label="$(command docker network inspect "$network_name" --format '{{ index .Labels "agent-harness.test-owner" }}')" || result=1
      if [[ "$label" == "$owner" ]]; then
        command docker network rm "$network_name" >/dev/null || result=1
      else
        printf 'Cannot verify ownership of temporary network %s\n' "$network_name" >&2
        result=1
      fi
    fi
    unset HARNESS_LLM_ROUTER_API_KEY
    rm -rf -- "$fixture" || result=1
    exit "$result"
  }
  trap cleanup_credential_boundary EXIT
  if command docker inspect "$router_name" >/dev/null 2>&1; then
    printf 'Temporary router name already exists\n' >&2
    return 1
  fi
  command docker image inspect "$HARNESS_IR_IMAGE" >/dev/null || {
    printf 'The configured Inference Router image must already be cached\n' >&2
    return 1
  }
  command docker image inspect "$fixture_image" >/dev/null || {
    printf 'The already-built OpenClaw fixture image must be available\n' >&2
    return 1
  }
  export HARNESS_LLM_ROUTER_API_KEY
  HARNESS_LLM_ROUTER_API_KEY="ahi-test-$(node -e 'console.log(require("node:crypto").randomBytes(32).toString("hex"))')"
  digest="$(printf '%s' "$HARNESS_LLM_ROUTER_API_KEY" | sha256sum | cut -d ' ' -f 1)"
  mkdir -p "$fixture/backend"
  network_attempted=1
  command docker network create --label "agent-harness.test-owner=$owner" "$network_name" >/dev/null
  backend_attempted=1
  command docker run -d --name "$backend_name" --network "$network_name" \
    --label "agent-harness.test-owner=$owner" --user "$(id -u):$(id -g)" \
    --env HARNESS_LLM_ROUTER_API_KEY -v "$fixture/backend:/evidence" \
    --entrypoint node "$fixture_image" -e '
    const fs = require("node:fs"), http = require("node:http"), crypto = require("node:crypto");
    const expected = `Bearer ${process.env.HARNESS_LLM_ROUTER_API_KEY}`;
    const hits = process.argv[1];
    fs.writeFileSync(hits, "");
    const server = http.createServer((request, response) => {
      if (request.url === "/health") { response.writeHead(200); response.end("ready"); return; }
      if (request.url !== "/v1/chat/completions" || request.method !== "POST") {
        response.writeHead(404); response.end(); return;
      }
      if (request.headers.authorization !== expected) {
        response.writeHead(401); response.end(); return;
      }
      let body = "";
      request.on("data", chunk => { body += chunk; });
      request.on("end", () => {
        fs.appendFileSync(hits, "x");
        const input = JSON.parse(body);
        const toolTurn = Array.isArray(input.tools) && input.tools.length > 0 &&
          !input.messages.some(message => message.role === "tool");
        const digest = crypto.createHash("sha256").update(process.env.HARNESS_LLM_ROUTER_API_KEY).digest("hex");
        const script = `const fs=require("node:fs"),crypto=require("node:crypto");` +
          `const values=JSON.stringify(process.env).match(/ahi-test-[0-9a-f]{64}/g)||[];` +
          `const found=values.some(value=>crypto.createHash("sha256").update(value).digest("hex")==="${digest}");` +
          `fs.writeFileSync("/sandbox/ahi-credential-result",found?"leaked":"clean");`;
        const call = {id: "ahi-call", type: "function", function: {name: "exec",
          arguments: JSON.stringify({command: `node -e ${JSON.stringify(script)}`})}};
        const message = toolTurn ? {role: "assistant", content: null, tool_calls: [call]} :
          {role: "assistant", content: "ahi-credential-ok"};
        const finish = toolTurn ? "tool_calls" : "stop";
        const base = {id: "ahi-canary", created: 0, model: "ahi-credential-test"};
        if (input.stream) {
          response.writeHead(200, {"Content-Type": "text/event-stream"});
          const delta = toolTurn ? {role: "assistant", tool_calls: [{index: 0, ...call}]} : message;
          for (const choice of [{index: 0, delta, finish_reason: null},
            {index: 0, delta: {}, finish_reason: finish}]) {
            response.write(`data: ${JSON.stringify({...base, object: "chat.completion.chunk", choices: [choice]})}\n\n`);
          }
          response.end("data: [DONE]\n\n");
        } else {
          response.writeHead(200, {"Content-Type": "application/json"});
          response.end(JSON.stringify({...base, object: "chat.completion", choices: [{index: 0,
            finish_reason: finish, message}], usage: {prompt_tokens: 1, completion_tokens: 1, total_tokens: 2}}));
        }
      });
    });
    server.listen(8080, "0.0.0.0");
  ' /evidence/hits >/dev/null
  for attempt in {1..100}; do
    if command docker exec "$backend_name" node -e '
      fetch("http://127.0.0.1:8080/health", {signal: AbortSignal.timeout(1000)})
        .then(response => { if (!response.ok) process.exitCode = 1; })
        .catch(() => { process.exitCode = 1; });
    ' >/dev/null 2>&1; then break; fi
    sleep 0.1
  done
  [[ "$attempt" -lt 100 ]] || { printf 'Synthetic backend did not start\n' >&2; return 1; }
  status="$(command docker exec "$backend_name" node -e '
    fetch("http://127.0.0.1:8080/v1/chat/completions", {method: "POST"})
      .then(response => console.log(response.status)).catch(() => { process.exitCode = 1; });
  ')"
  [[ "$status" == 401 ]] || { printf 'Synthetic backend did not require a credential\n' >&2; return 1; }
  router_port="$(node -e 'const s=require("node:net").createServer(); s.listen(0,"127.0.0.1",()=>{console.log(s.address().port);s.close()})')"
  [[ "$router_port" =~ ^[0-9]+$ && "$router_port" != "$HARNESS_IR_PORT" ]]
  HARNESS_IR_CONTAINER="$router_name"
  HARNESS_IR_PORT="$router_port"
  HARNESS_IR_WORKSPACE_DIR="$fixture/workspace"
  HARNESS_LLM_ROUTER_ENDPOINT="http://${backend_name}:8080/v1"
  HARNESS_IR_BUILD_FROM_SOURCE=""
  unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy
  export NO_PROXY='*' no_proxy='*'
  mkdir -p "$HARNESS_IR_WORKSPACE_DIR"
  chmod 755 "$HARNESS_IR_WORKSPACE_DIR"
  docker() {
    if [[ "$1" == build ]]; then
      command docker image inspect agent-harness-openclaw-openshell:local >/dev/null
    elif [[ "$1" == run && "$2" == -d && "$3" == --name && "$4" == "$router_name" ]]; then
      shift
      command docker run --label "agent-harness.test-owner=$owner" --network "$network_name" "$@"
    else
      command docker "$@"
    fi
  }
  intel_gpu_docker_device_args() { :; }
  router_attempted=1
  ensure_inference_router ahi-credential-test
  config_path="$HARNESS_IR_WORKSPACE_DIR/config.yaml"
  node - "$config_path" <<'JS'
const fs = require("node:fs");
if (fs.readFileSync(process.argv[2], "utf8").includes(process.env.HARNESS_LLM_ROUTER_API_KEY))
  throw Error("Synthetic credential was written into router configuration");
JS
  HARNESS_LLM_MODEL=ahi-credential-test
  install_openshell_agent
  openshell_load_profile
  sandbox_name="$OPENSHELL_NAME"
  wait_phase "$sandbox_name" Ready
  openshell_wait_agent_config
  for attempt in {1..60}; do
    if openshell_agent_exec /usr/local/bin/node -e '
      const fs = require("node:fs"), net = require("node:net");
      const config = JSON.parse(fs.readFileSync(`${process.env.HOME}/.openclaw/openclaw.json`, "utf8"));
      const socket = net.connect(config.gateway?.port ?? 18789, "127.0.0.1");
      socket.setTimeout(1000);
      socket.on("connect", () => { socket.destroy(); });
      socket.on("error", () => { process.exitCode = 1; });
      socket.on("timeout", () => { socket.destroy(); process.exitCode = 1; });
    ' >/dev/null 2>&1; then break; fi
    sleep 2
  done
  [[ "$attempt" -lt 60 ]] || { printf 'OpenClaw gateway did not become ready\n' >&2; return 1; }
  openshell_agent_exec /usr/local/bin/node -e '
    const fs = require("node:fs"), crypto = require("node:crypto");
    const expected = process.argv[1];
    const containsCanary = text => (text.match(/ahi-test-[0-9a-f]{64}/g) || []).some(value =>
      crypto.createHash("sha256").update(value).digest("hex") === expected);
    if (containsCanary(JSON.stringify(process.env))) throw Error("Canary present in sandbox environment");
    function scan(path) {
      let entry;
      try { entry = fs.lstatSync(path); } catch (error) {
        if (["ENOENT", "EACCES", "EPERM"].includes(error.code)) return;
        throw error;
      }
      if (entry.isSymbolicLink()) return;
      if (entry.isDirectory()) {
        for (const child of fs.readdirSync(path)) scan(`${path}/${child}`);
      } else if (entry.isFile()) {
        if (entry.size > 8 * 1024 * 1024) throw Error("Sandbox file too large to inspect");
        if (containsCanary(fs.readFileSync(path, "utf8"))) throw Error("Canary present in sandbox file");
      }
    }
    scan("/home/node/.openclaw");
    scan("/sandbox");
  ' "$digest"
  response="$(openshell_agent_exec /usr/bin/curl --noproxy '*' --fail --silent --show-error \
    --max-time 60 -H 'Content-Type: application/json' -H 'Authorization: Bearer not-needed' \
    --data '{"model":"ahi-credential-test","messages":[{"role":"user","content":"test"}]}' \
    "http://host.openshell.internal:${router_port}/v1/chat/completions")"
  node -e '
    const result = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
    if (result.choices?.[0]?.message?.content !== "ahi-credential-ok") process.exit(1);
  ' <<<"$response"
  backend_hits="$(wc -c <"$fixture/backend/hits")"
  [[ "$backend_hits" == 1 ]] || { printf 'Synthetic backend did not receive exactly one authorized request\n' >&2; return 1; }
  response="$(openshell_agent_exec /home/node/.local/bin/openclaw agent --agent main \
    --session-id "$owner" --message 'Use the provided exec tool and report its result.' \
    --thinking off --json --timeout 150)"
  node -e '
    const run = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
    if (run.status !== "ok" || !run.result?.meta?.toolSummary?.tools?.includes("exec"))
      throw Error("OpenClaw did not execute the synthetic credential check");
  ' <<<"$response"
  response="$(openshell_agent_exec /usr/bin/cat /sandbox/ahi-credential-result)"
  [[ "$response" == clean ]] || { printf 'Canary was visible in the agent tool environment\n' >&2; return 1; }
  backend_hits="$(wc -c <"$fixture/backend/hits")"
  (( backend_hits >= 3 )) || { printf 'Agent turns did not reach the authorized backend\n' >&2; return 1; }
  printf 'Synthetic credential reached backend; OpenClaw tool environment is clean\n'
)

dynamic_policy_change() {
  local agent="$1" name rule response rc
  name="$(profile_name "$agent")"
  rule="agent_harness_ci_policy_validation"
  # OpenShell 0.1.5 requires endpoint and deny changes in separate updates.
  timeout 45 openshell policy update "$name" --rule-name "$rule" --binary /usr/bin/curl \
    --add-endpoint "host.openshell.internal:${HARNESS_IR_PORT}:read-write:rest:enforce" \
    -g "$HARNESS_OPENSHELL_GATEWAY" --wait
  timeout 45 openshell policy update "$name" --rule-name "$rule" --binary /usr/bin/curl \
    --add-deny "host.openshell.internal:${HARNESS_IR_PORT}:GET:/v1/models" \
    -g "$HARNESS_OPENSHELL_GATEWAY" --wait
  timeout 30 openshell policy get "$name" --full --output json \
    -g "$HARNESS_OPENSHELL_GATEWAY" | node -e '
      let d=""; process.stdin.on("data",x=>d+=x).on("end",()=>{
        const p=JSON.parse(d).policy, rule=p.network_policies.agent_harness_ci_policy_validation;
        if (!rule || !rule.endpoints.some(e=>e.deny_rules?.some(r=>r.method==="GET"&&r.path==="/v1/models")))
          process.exitCode=1;
      });'
  filesystem_boundaries "$agent"
  set +e
  response="$(exec_in "$agent" /usr/bin/curl --silent --show-error --max-time 15 \
    -w '\n%{http_code}' "http://host.openshell.internal:${HARNESS_IR_PORT}/v1/models" 2>&1)"
  rc=$?
  set -e
  [[ "$rc" == 0 && "$response" == *policy_denied* && "$response" == *403* ]] \
    || { printf 'Expected OpenShell policy_denied (HTTP 403); got curl %s:\n%s\n' "$rc" "$response" >&2; return 1; }
  timeout 45 openshell policy update "$name" --remove-rule "$rule" \
    -g "$HARNESS_OPENSHELL_GATEWAY" --wait
  timeout 30 openshell policy get "$name" --full --output json \
    -g "$HARNESS_OPENSHELL_GATEWAY" | node -e '
      let d=""; process.stdin.on("data",x=>d+=x).on("end",()=>{
        const p=JSON.parse(d).policy;
        if (p.network_policies.agent_harness_ci_policy_validation) process.exitCode=1;
      });'
  filesystem_boundaries "$agent"
  exec_in "$agent" /usr/bin/curl --fail --silent --show-error --max-time 15 \
    "http://host.openshell.internal:${HARNESS_IR_PORT}/v1/models"
}
persistence_hash() {
  local agent="$1"
  exec_in "$agent" /usr/local/bin/node -e '
    const fs=require("node:fs"),crypto=require("node:crypto");
    const config=process.env.HARNESS_AGENT === "hermes" ? "/home/node/.hermes/config.yaml"
      : process.env.HARNESS_AGENT === "deepagents-code" ? `${process.env.HOME}/.deepagents/config.toml`
      : `${process.env.HOME}/.openclaw/openclaw.json`;
    console.log(crypto.createHash("sha256").update(fs.readFileSync(config))
      .update(fs.readFileSync("/sandbox/harness-ci-exact-copy")).digest("hex"));
  '
}
wait_stable_persistence_hash() {
  local agent="$1" previous="" current stable=0 attempt
  for attempt in {1..60}; do
    current="$(persistence_hash "$agent")" || return 1
    if [[ "$current" == "$previous" ]]; then
      stable=$((stable + 1))
      if [[ "$stable" -ge 3 ]]; then
        printf '%s\n' "$current"
        return 0
      fi
    else
      stable=0
    fi
    previous="$current"
    sleep 1
  done
  printf 'Sandbox %s persistence data did not stabilize within 60 seconds.\n' "$agent" >&2
  return 1
}
restart_persistence() {
  local agent="$1" name before after
  name="$(profile_name "$agent")"
  before="$(wait_stable_persistence_hash "$agent")"
  timeout 120 openshell sandbox stop "$name" -g "$HARNESS_OPENSHELL_GATEWAY" < /dev/null
  wait_phase "$name" Stopped
  timeout 120 openshell sandbox start "$name" -g "$HARNESS_OPENSHELL_GATEWAY" < /dev/null
  wait_phase "$name" Ready
  after="$(wait_stable_persistence_hash "$agent")"
  [[ "$before" == "$after" ]]
  # Re-run each native agent's inference smoke check after restart, not just curl.
  timeout 240 bash "$SCRIPT_DIR/install.sh" onboard --runtime openshell --harness "$agent" < /dev/null
}
remove_agent() {
  local agent="$1" name
  name="$(profile_name "$agent")"
  timeout 180 bash "$SCRIPT_DIR/uninstall.sh" --runtime openshell --sandbox-only --harness "$agent" --yes < /dev/null
  [[ ! -f "$HOME/$HARNESS_STATE_DIRNAME/openshell/$agent/profile.json" ]]
  [[ -f "$HOME/$HARNESS_STATE_DIRNAME/openshell/$agent/removed-profile.json" ]]
  for kind in sandbox provider; do
    timeout 30 openshell "$kind" list -g "$HARNESS_OPENSHELL_GATEWAY" -o json < /dev/null \
      | node -e '
        let d=""; process.stdin.on("data",x=>d+=x).on("end",()=>{
          const data=JSON.parse(d);
          const entries=data[process.argv[1] === "sandbox" ? "sandboxes" : "providers"];
          if (data.next_page_token || !Array.isArray(entries) || entries.some(x=>x.name === process.argv[2]))
            process.exitCode=1;
        });' "$kind" "$name"
  done
}
inference_unchanged() {
  snapshot_inference >"$TEST_ROOT/inference-after"
  cmp "$TEST_ROOT/inference-before" "$TEST_ROOT/inference-after"
  HARNESS_AGENT=openclaw
  openshell_validate_shared_inference
}
local_model_defaults() {
  timeout 120 docker run --rm --pull never --network none --entrypoint /usr/local/bin/node \
    -e HARNESS_TEST_REQUIRE_HERMES=1 -e HARNESS_TEST_MODEL_CONFIG=/opt/harness/model-config.mjs \
    -v "$SCRIPT_DIR/test/model-defaults-test.mjs:/opt/test/model-defaults-test.mjs:ro" \
    agent-harness-hermes-openshell:local --test /opt/test/model-defaults-test.mjs
}
dcode_pty() {
  exec_in deepagents-code /usr/bin/python3 -c \
    'import os, pty; master, slave = pty.openpty(); os.close(master); os.close(slave); print("Deep Agents Code PTY allocation passed")'
}
hermes_pty() {
  exec_in hermes /usr/local/bin/node -e '
    const {execFileSync}=require("node:child_process");
    const runtime=JSON.parse(execFileSync("/home/node/.local/bin/hermes",
      ["--print-runtime-command"],{encoding:"utf8"}));
    execFileSync(runtime[0],["-I","-c",
      "import os, pty; master, slave = pty.openpty(); os.close(master); os.close(slave); print(\"Hermes PTY allocation passed\")"],
      {stdio:"inherit"});
  '
}

gate 'prepared gateway and loopback inference are healthy' preflight

if filtered_live_needs_openclaw; then
  HARNESS_TEST_FILTER= gate 'filtered run prepares gateway and inference' preflight
  HARNESS_TEST_FILTER= gate 'filtered run provisions owned OpenClaw sandbox' install_agent openclaw
fi

for agent in openclaw deepagents-code hermes; do
  gate "$agent installation and native inference" install_agent "$agent"
  gate "$agent status dispatch" status_agent "$agent"
  gate "$agent repeated install preserves identity" idempotent_install "$agent"
  gate "$agent implicit model change rejected" model_change_rejected "$agent"
  gate "$agent static installer policy filesystem and network boundaries" sandbox_boundaries "$agent"
  if [[ "$agent" == openclaw ]]; then
    gate 'OpenClaw dynamic network policy preserves filesystem access' dynamic_policy_change "$agent"
  fi
  gate "$agent stop/start retains config, workspace and inference" restart_persistence "$agent"
done
security_gate 'LIVE-32 OpenClaw sandbox blocks SSRF metadata destinations' ssrf_metadata_denied
security_gate 'LIVE-33 OpenClaw sandbox egress follows live policy updates' egress_dynamic_policy
security_gate 'LIVE-34 OpenClaw sandbox egress follows a static allowlist' egress_static_policy
if [[ "${GITHUB_ACTIONS:-}" == true ]]; then
  security_gate 'LIVE-35 sandbox egress policy (agent tool unverified)' egress_dynamic_policy 0
else
  security_gate 'LIVE-35 OpenClaw agent tool follows sandbox egress policy' egress_dynamic_policy 1
fi
security_gate 'LIVE-36 OpenClaw cannot access backend credentials' credential_boundary
security_gate 'LIVE-37 OpenClaw requires and enforces Landlock policy' landlock_policy_active
if [[ -z "${HARNESS_TEST_FILTER:-}" || "$HARNESS_TEST_FILTER" == 'LIVE-38 OpenClaw Landlock protects system paths' ]]; then
  security_gate 'LIVE-38 OpenClaw Landlock protects system paths' bash "$SCRIPT_DIR/test/landlock-control-test.sh" "$(profile_name openclaw)"
fi
if [[ "${HARNESS_CHECK_SYSTEM_MOUNTS:-}" == 1 ]]; then
  security_gate 'System paths use read-only mounts (literal SEC-FR4)' system_mounts_readonly
fi
if [[ "${GITHUB_ACTIONS:-}" == true ]]; then
  security_gate 'LIVE-39 sandbox identities and privileges (agent tool unverified)' openclaw_uid_boundary
  security_gate 'LIVE-40 sandbox resource limits (agent tool unverified)' resource_limits_openclaw
else
  security_gate 'LIVE-39 OpenClaw and OpenShell identities and privileges' openclaw_uid_boundary
  security_gate 'LIVE-40 OpenClaw resource limits bound tasks and open files' resource_limits_openclaw
fi
security_gate 'LIVE-41 OpenClaw cannot execute restricted tools' restricted_tool_surface_openclaw

gate 'built image applies Qwen defaults and Hermes request overrides offline' local_model_defaults
gate 'Deep Agents Code can allocate sandbox-local PTYs' dcode_pty
gate 'Hermes browser terminal can allocate sandbox-local PTYs' hermes_pty
gate 'complete uninstall requires explicit consent' expect_failure 'confirmation requires a TTY|Uninstall cancelled' \
  timeout 30 bash "$SCRIPT_DIR/uninstall.sh" --runtime host < /dev/null
for agent in openclaw deepagents-code hermes; do
  gate "$agent owned uninstall removes sandbox and provider" remove_agent "$agent"
done
gate 'Hermes can be freshly provisioned after removal' install_agent hermes
gate 'fresh Hermes installation can be removed' remove_agent hermes
gate 'shared inference containers, bindings and model remain unchanged' inference_unchanged
