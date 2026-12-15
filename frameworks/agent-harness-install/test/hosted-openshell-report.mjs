// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import {createHash} from "node:crypto";
import {execFileSync, spawn, spawnSync} from "node:child_process";
import {fileURLToPath, pathToFileURL} from "node:url";
import {validateRuntimeTap} from "./tap-summary.mjs";

export const stages = ["preflight", "prepare", "integration", "uninstall"];

export function candidatePins(source, version, checksum) {
  if (typeof version !== "string" || version.length > 128 ||
      !/^(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$/.test(version))
    throw Error("Invalid candidate OpenShell version");
  if (typeof checksum !== "string" || !/^[a-f0-9]{64}$/.test(checksum))
    throw Error("Invalid candidate installer SHA-256");
  for (const [name, value] of [["HARNESS_OPENSHELL_VERSION", version], ["HARNESS_OPENSHELL_INSTALL_SHA256", checksum]]) {
    const pattern = new RegExp(`^${name}="[^"\\r\\n]*"$`, "gm");
    if ([...source.matchAll(pattern)].length !== 1) throw Error(`Expected exactly one ${name} pin`);
    source = source.replace(pattern, `${name}="${value}"`);
  }
  return source;
}

export async function discoverOpenShellRelease(source, {getJson, getBytes}) {
  const pins = [...source.matchAll(/^HARNESS_OPENSHELL_VERSION="([^"\r\n]+)"$/gm)];
  if (pins.length !== 1) throw Error("Expected exactly one OpenShell version pin");
  const parseVersion = version => {
    const match = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$/.exec(version);
    if (!match || version.length > 128) throw Error("Invalid OpenShell version");
    return {numbers: match.slice(1, 4).map(BigInt), prerelease: match[4]};
  };
  const current = parseVersion(pins[0][1]);
  const release = await getJson("/repos/ai-openshell/openshell/releases/latest");
  if (release.draft !== false || release.prerelease !== false || typeof release.tag_name !== "string" || !release.tag_name.startsWith("v"))
    throw Error("Expected a published stable OpenShell release tag");
  const version = release.tag_name.slice(1);
  const candidate = parseVersion(version);
  if (candidate.prerelease) throw Error("Expected a stable OpenShell release");
  const order = candidate.numbers.findIndex((number, index) => number !== current.numbers[index]);
  if (order < 0 ? !current.prerelease : candidate.numbers[order] < current.numbers[order])
    return {available: false, version};
  const commit = await getJson(`/repos/ai-openshell/openshell/commits/${release.tag_name}`);
  if (typeof commit.sha !== "string" || !/^[a-f0-9]{40}$/.test(commit.sha)) throw Error("Invalid release commit");
  const installer = await getBytes(`https://raw.githubusercontent.com/ai-openshell/openshell/${commit.sha}/install.sh`);
  if (!Buffer.isBuffer(installer) || installer.length === 0 || installer.length > 2 * 1024 * 1024)
    throw Error("Invalid OpenShell installer content");
  const checksum = createHash("sha256").update(installer).digest("hex");
  candidatePins(source, version, checksum);
  return {available: true, version, checksum, releaseCommit: commit.sha};
}

export async function publishOpenShellUpgrade({repository, baseCommit, source, version, checksum, releaseCommit, runId}, request) {
  if (!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(repository) || !/^[a-f0-9]{40}$/.test(baseCommit) ||
      !/^[a-f0-9]{40}$/.test(releaseCommit) || !/^[0-9]+$/.test(runId)) throw Error("Invalid upgrade metadata");
  const updated = candidatePins(source, version, checksum);
  const [owner] = repository.split("/");
  const repo = `/repos/${repository}`;
  const branch = `automation/openshell-${version}`;
  const query = new URLSearchParams({state: "open", head: `${owner}:${branch}`, base: "main"});
  const existing = await request("GET", `${repo}/pulls?${query}`);
  if (!Array.isArray(existing)) throw Error("Invalid pull request response");
  if (existing.length) return {existing: true, url: existing[0].html_url};
  const base = await request("GET", `${repo}/git/ref/heads/main`);
  if (base?.object?.sha !== baseCommit) throw Error("Main changed after acceptance; rerun validation");
  if (await request("GET", `${repo}/git/ref/heads/${branch}`, undefined, true))
    throw Error("Upgrade branch already exists without an open PR; manual review required");
  await request("POST", `${repo}/git/refs`, {ref: `refs/heads/${branch}`, sha: baseCommit});
  const file = "frameworks/agent-harness-install/scripts/lib/openshell.sh";
  const bytes = Buffer.from(source);
  const blob = createHash("sha1").update(`blob ${bytes.length}\0`).update(bytes).digest("hex");
  await request("PUT", `${repo}/contents/${file}`, {
    message: `chore(agent-harness): upgrade OpenShell to ${version}`,
    content: Buffer.from(updated).toString("base64"), sha: blob, branch
  });
  const current = await request("GET", `${repo}/git/ref/heads/main`);
  if (current?.object?.sha !== baseCommit) throw Error("Main changed after acceptance; review the generated branch and rerun validation");
  const body = [
    `Updates the OpenShell version and installer SHA-256 to ${version}.`, "",
    `- Validated AHI commit: ${baseCommit}`,
    `- OpenShell release commit: ${releaseCommit}`,
    `- Installer SHA-256: ${checksum}`,
    `- Passing hosted sandbox-control validation and artifacts: https://github.com/${repository}/actions/runs/${runId}`, "",
    "Agent-launched tool behavior and resource-limit enforcement require separate non-GitHub live qualification.",
    "The installer checksum is derived from the upstream release commit, not independently authenticated.",
    "Review upstream provenance, release notes, compatibility and version-specific documentation before merging.",
    "GitHub Actions PR checks and repository review requirements still apply."
  ].join("\n");
  const pr = await request("POST", `${repo}/pulls`, {title: `chore(agent-harness): upgrade OpenShell to ${version}`, head: branch, base: "main", body});
  if (!pr?.html_url) throw Error("Pull request creation did not return a URL");
  return {existing: false, url: pr.html_url};
}

export function githubHeaders(token) {
  const headers = {"Accept": "application/vnd.github+json", "User-Agent": "agent-harness-openshell-upgrade", "X-GitHub-Api-Version": "2022-11-28"};
  if (token) headers.Authorization = `Bearer ${token}`;
  return headers;
}

export function writeDiscoveryOutput(release, outputFile = process.env.GITHUB_OUTPUT) {
  if (outputFile) {
    for (const [name, value] of Object.entries(release)) fs.appendFileSync(outputFile, `${name}=${value}\n`);
  } else {
    console.log(JSON.stringify(release));
  }
}

export async function githubRequest(method, resource, body, allowMissing = false) {
  if (method !== "GET" && !process.env.GH_TOKEN) throw Error("GH_TOKEN is required for GitHub write operations");
  const response = await fetch(`https://api.github.com${resource}`, {
    method,
    headers: githubHeaders(process.env.GH_TOKEN),
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: AbortSignal.timeout(30000)
  });
  if (allowMissing && response.status === 404) return null;
  if (!response.ok) throw Error(`GitHub API ${method} ${resource.split("?")[0]} failed: ${response.status}`);
  return response.json();
}

async function installerBytes(url) {
  const response = await fetch(url, {signal: AbortSignal.timeout(30000)});
  if (!response.ok) throw Error(`OpenShell installer download failed: ${response.status}`);
  const length = Number(response.headers.get("content-length"));
  if (length > 2 * 1024 * 1024) throw Error("OpenShell installer is too large");
  return Buffer.from(await response.arrayBuffer());
}

export function retryAcceptanceCleanup(stateDirectory, {
  home = process.env.HOME,
  uninstaller = fileURLToPath(new URL("../uninstall.sh", import.meta.url)),
  execute = spawnSync
} = {}) {
  if (!/^\.agent-harness-ci-[a-f0-9]{16}$/.test(stateDirectory) ||
      typeof home !== "string" || !path.isAbsolute(home))
    throw Error("Invalid acceptance ownership root");
  const inspect = (file, directory) => {
    let stat;
    try { stat = fs.lstatSync(file); }
    catch (error) { if (error.code === "ENOENT") return; throw error; }
    if (stat.isSymbolicLink() || (directory ? !stat.isDirectory() : !stat.isFile()) ||
        (process.getuid && stat.uid !== process.getuid()))
      throw Error(`Unsafe acceptance ownership path: ${file}`);
    return stat;
  };
  const root = path.join(home, stateDirectory);
  if (!inspect(root, true) || !inspect(path.join(root, "openshell"), true)) return 0;
  const agents = ["openclaw", "deepagents-code", "hermes"].filter(agent => {
    const directory = path.join(root, "openshell", agent);
    return inspect(directory, true) && inspect(path.join(directory, "profile.json"), false);
  });
  let result = 0;
  for (const agent of agents) {
    const child = execute("timeout", ["180", "bash", uninstaller,
      "--runtime", "openshell", "--sandbox-only", "--harness", agent, "--yes"], {
      env: {...process.env, HOME: home, HARNESS_STATE_DIRNAME: stateDirectory},
      stdio: "inherit"
    });
    if (child.status !== 0 || child.error || child.signal) result = 1;
  }
  return result;
}

export function sampleResources(directory) {
  let usedMemoryBytes = null;
  if (process.platform === "linux") {
    const memory = fs.readFileSync("/proc/meminfo", "utf8");
    const total = /^MemTotal:\s+(\d+) kB$/m.exec(memory);
    const available = /^MemAvailable:\s+(\d+) kB$/m.exec(memory);
    if (total && available) usedMemoryBytes = (Number(total[1]) - Number(available[1])) * 1024;
  }
  const disk = fs.statfsSync(directory);
  return {usedMemoryBytes, usedDiskBytes: (disk.blocks - disk.bfree) * disk.bsize};
}

export function collectInferenceDiagnostics(directory, label, {execute = spawnSync, environment = process.env} = {}) {
  if (!/^[a-z0-9-]{1,48}$/.test(label)) throw Error("Invalid inference diagnostics label");
  const categories = {
    timeout: /\b(?:timeout|timed out|deadline exceeded)\b/i,
    rateLimit: /\b429\b|rate.?limit|too many requests/i,
    http429: /(?:\bHTTP(?:\/\d(?:\.\d)?)?["'\s:]+429\b|\bstatus(?:_code)?["'\s:=]+429\b)/i,
    serverError: /\b5\d\d\b/,
    cancelled: /\bcancel(?:led|ed|lation)?\b/i,
    memory: /out.of.memory|cannot allocate memory|oom.?kill/i,
    error: /\b(?:error|exception|fatal)\b/i,
    warning: /\b(?:warning|warn)\b/i
  };
  const command = args => {
    const result = execute("docker", args, {encoding: "utf8", timeout: 15000, maxBuffer: 2 * 1024 * 1024});
    if (result.error || result.status !== 0) return null;
    return `${result.stdout ?? ""}\n${result.stderr ?? ""}`;
  };
  const percent = value => {
    const match = /^(\d+(?:\.\d+)?)%$/.exec(value ?? "");
    return match ? Number(match[1]) : null;
  };
  const services = {};
  for (const [service, name] of [
    ["router", environment.HARNESS_IR_CONTAINER || "agent-harness-install-ir"],
    ["modelServer", environment.HARNESS_OVMS_CONTAINER || "agent-harness-install-ovms"]
  ]) {
    if (!/^[a-zA-Z0-9][a-zA-Z0-9_.-]*$/.test(name)) throw Error("Invalid inference container name");
    const stateText = command(["inspect", "--format", "{{json .State}}", name]);
    const statsText = command(["stats", "--no-stream", "--format", "{{json .}}", name]);
    const logText = command(["logs", "--tail", "2000", "--timestamps", name]);
    let state = null, stats = null;
    try {
      const item = JSON.parse(stateText);
      state = {running: typeof item.Running === "boolean" ? item.Running : null,
        oomKilled: typeof item.OOMKilled === "boolean" ? item.OOMKilled : null,
        exitCode: Number.isInteger(item.ExitCode) ? item.ExitCode : null};
    } catch { state = null; }
    try {
      const item = JSON.parse(statsText);
      stats = {cpuPercent: percent(item.CPUPerc), memoryPercent: percent(item.MemPerc),
        pids: /^\d+$/.test(item.PIDs ?? "") ? Number(item.PIDs) : null};
    } catch { stats = null; }
    let logs = null;
    if (logText !== null) {
      const lines = logText.split(/\r?\n/).filter(Boolean);
      const counts = Object.fromEntries(Object.keys(categories).map(key => [key, 0]));
      const lastSeen = {};
      for (const line of lines) for (const [key, pattern] of Object.entries(categories)) {
        if (!pattern.test(line)) continue;
        counts[key]++;
        const timestamp = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z)\s/.exec(line)?.[1];
        if (timestamp) lastSeen[key] = timestamp;
      }
      logs = {sampledLines: lines.length, counts, lastSeen};
    }
    services[service] = {state, stats, logs};
  }
  fs.mkdirSync(directory, {recursive: true});
  fs.writeFileSync(path.join(directory, `inference-${label}.json`), JSON.stringify({capturedAt: new Date().toISOString(), services}, null, 2));
}

export async function runStage(stage, directory, command, args) {
  if (!stages.includes(stage) || !command) throw Error("A known stage and executable are required");
  fs.mkdirSync(directory, {recursive: true});
  const started = Date.now();
  const peaks = sampleResources(directory);
  const sample = () => {
    const current = sampleResources(directory);
    for (const key of Object.keys(peaks))
      if (current[key] !== null) peaks[key] = Math.max(peaks[key] ?? 0, current[key]);
  };
  const child = spawn(command, args, {stdio: "inherit"});
  const forward = signal => child.kill(signal);
  const interrupt = () => forward("SIGINT");
  const terminate = () => forward("SIGTERM");
  process.on("SIGINT", interrupt);
  process.on("SIGTERM", terminate);
  const timer = setInterval(sample, 5000);
  let spawnError;
  child.on("error", error => { spawnError = error.message; });
  const result = await new Promise(resolve => child.on("close", (code, signal) => resolve({code, signal})));
  clearInterval(timer);
  process.off("SIGINT", interrupt);
  process.off("SIGTERM", terminate);
  sample();
  const record = {stage, ...result, spawnError, seconds: (Date.now() - started) / 1000, ...peaks};
  fs.writeFileSync(path.join(directory, `${stage}.json`), JSON.stringify(record, null, 2));
  return Number.isInteger(result.code) && result.code >= 0 ? result.code : 1;
}

export function buildSummary(directory, outcomes) {
  const metadata = JSON.parse(fs.readFileSync(path.join(directory, "metadata.json"), "utf8"));
  const records = stages.map(stage => {
    const file = path.join(directory, `${stage}.json`);
    const record = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, "utf8")) : {stage};
    if (record.stage !== stage) throw Error(`Stage receipt mismatch: ${stage}`);
    return record;
  });
  let success = records.every(record => outcomes[record.stage] === "success" && record.code === 0 &&
    record.signal === null && Number.isFinite(record.seconds) && record.seconds >= 0);
  if (metadata.candidateVersion || metadata.candidateInstallerSha256)
    success &&= /^[a-f0-9]{64}$/.test(metadata.candidateInstallerSha256 ?? "") &&
      metadata.openshellVersion === `openshell ${metadata.candidateVersion}`;
  let acceptance;
  try {
    const result = validateRuntimeTap(fs.readFileSync(path.join(directory, "integration.tap"), "utf8"));
    acceptance = `${result.passed} passed, zero failed, zero skipped`;
  } catch {
    success = false;
    acceptance = "Missing, incomplete, failing or skipped acceptance evidence";
  }
  const measured = records.reduce((total, record) => total + (record.seconds ?? 0), 0);
  const gib = bytes => Number.isFinite(bytes) ? (bytes / 1024 ** 3).toFixed(2) : "unavailable";
  const peak = key => {
    const values = records.map(record => record[key]).filter(Number.isFinite);
    return values.length ? Math.max(...values) : null;
  };
  const escape = value => String(value ?? "unavailable").replace(/[\r\n|`<>]/g, " ");
  const lines = [
    "## GitHub-hosted OpenShell sandbox-control validation", "",
    `**Result: ${success ? "passed for hosted sandbox-control scope" : "failed or incomplete"}.** ${acceptance}.`,
    "LIVE-35/39/40 agent-launched tool behavior and resource-limit enforcement are not verified on GitHub Actions; they require separate non-GitHub live qualification.", "",
    `${metadata.eventName === "pull_request" ? "Tested merge commit" : "Tested commit"}: ${escape(metadata.commit)}; OpenShell: ${escape(metadata.openshellVersion)}.`,
    ...(metadata.eventName === "pull_request" ? [`PR head commit: ${escape(metadata.headCommit)}.`] : []),
    ...(metadata.candidateVersion || metadata.candidateInstallerSha256 ? [
      `Requested candidate: ${escape(metadata.candidateVersion)}; installer SHA-256: ${escape(metadata.candidateInstallerSha256)}.`
    ] : []),
    `Runner: ${escape(metadata.imageOS)} ${escape(metadata.imageVersion)}; kernel: ${escape(metadata.kernel)}.`,
    `CPU model: ${escape(metadata.model)} @ ${escape(metadata.modelRevision)}.`, "",
    "| Stage | Outcome | Seconds |", "|---|---|---:|",
    ...records.map(record => `| ${record.stage} | ${escape(outcomes[record.stage])} | ${record.seconds?.toFixed(1) ?? "missing"} |`),
    "",
    `Measured stage time: ${(measured / 60).toFixed(1)} minutes.`,
    `Sampled peak whole-VM used RAM: ${gib(peak("usedMemoryBytes"))} GiB; filesystem used: ${gib(peak("usedDiskBytes"))} GiB.`,
    "Samples include other VM processes and filesystem contents, not just this job; brief peaks may be missed.", "",
    "Consult [GitHub Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions) for current hosted-runner pricing.",
    "No external inference API is used. This small CPU fixture does not qualify the default 9B model or Intel GPU behavior.", ""
  ];
  return {success, markdown: lines.join("\n")};
}

function writeMetadata(directory) {
  fs.mkdirSync(directory, {recursive: true});
  const file = path.join(directory, "metadata.json");
  const previous = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, "utf8")) : {};
  let openshellVersion = previous.openshellVersion;
  try { openshellVersion = execFileSync("openshell", ["--version"], {encoding: "utf8", stdio: ["ignore", "pipe", "ignore"]}).trim(); }
  catch { openshellVersion = previous.openshellVersion; }
  fs.writeFileSync(file, JSON.stringify({
    commit: process.env.GITHUB_SHA,
    eventName: process.env.GITHUB_EVENT_NAME,
    headCommit: process.env.HOSTED_PR_HEAD_SHA,
    imageOS: process.env.ImageOS,
    imageVersion: process.env.ImageVersion,
    kernel: os.release(),
    model: process.env.HOSTED_MODEL_REPO,
    modelRevision: process.env.HARNESS_HF_MODEL_REVISION,
    candidateVersion: process.env.HOSTED_CANDIDATE_VERSION,
    candidateInstallerSha256: process.env.HOSTED_CANDIDATE_INSTALLER_SHA256,
    openshellVersion
  }, null, 2));
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [operation, ...args] = process.argv.slice(2);
  if (operation === "metadata" && args.length === 1) writeMetadata(args[0]);
  else if (operation === "discover" && args.length === 1) {
    const release = await discoverOpenShellRelease(fs.readFileSync(args[0], "utf8"), {
      getJson: resource => githubRequest("GET", resource), getBytes: installerBytes
    });
    writeDiscoveryOutput(release);
    console.log(release.available ? `New stable OpenShell release: ${release.version}` : `No newer stable OpenShell release: ${release.version}`);
  } else if (operation === "open-pr" && args.length === 1) {
    const result = await publishOpenShellUpgrade({
      repository: process.env.GITHUB_REPOSITORY, baseCommit: process.env.GITHUB_SHA,
      source: fs.readFileSync(args[0], "utf8"), version: process.env.CANDIDATE_VERSION,
      checksum: process.env.CANDIDATE_CHECKSUM, releaseCommit: process.env.CANDIDATE_RELEASE_COMMIT,
      runId: process.env.GITHUB_RUN_ID
    }, githubRequest);
    console.log(`${result.existing ? "Existing" : "Created"} upgrade PR: ${result.url}`);
  }
  else if (operation === "candidate" && args.length === 3)
    fs.writeFileSync(args[2], candidatePins(fs.readFileSync(args[2], "utf8"), args[0], args[1]));
  else if (operation === "cleanup" && args.length === 1)
    process.exitCode = retryAcceptanceCleanup(args[0]);
  else if (operation === "inference-diagnostics" && args.length === 2)
    collectInferenceDiagnostics(args[0], args[1]);
  else if (operation === "run" && args[2] === "--")
    process.exitCode = await runStage(args[0], args[1], args[3], args.slice(4));
  else if (operation === "summary" && args.length === 1) {
    const {success, markdown} = buildSummary(args[0], JSON.parse(process.env.HOSTED_STEP_OUTCOMES ?? "{}"));
    console.log(markdown);
    if (process.env.GITHUB_STEP_SUMMARY) fs.appendFileSync(process.env.GITHUB_STEP_SUMMARY, markdown);
    process.exitCode = success ? 0 : 1;
  } else throw Error("Usage: hosted-openshell-report.mjs metadata|summary <directory> OR inference-diagnostics <directory> <label> OR cleanup <acceptance-state-name> OR run <stage> <directory> -- <executable> [args]");
}