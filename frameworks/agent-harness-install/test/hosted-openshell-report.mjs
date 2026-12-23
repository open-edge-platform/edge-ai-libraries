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
const MAX_STALE_ACCEPTANCE_RETRIES = 2;
const OPENSHELL_UPGRADE_RELEASE_TAG = "v0.1.12";

function staleAcceptanceError(message) {
  const error = Error(message);
  error.code = "STALE_ACCEPTANCE";
  return error;
}

async function dispatchFreshAcceptance(repository, retryCount, request) {
  if (retryCount >= MAX_STALE_ACCEPTANCE_RETRIES)
    throw Error(`Acceptance remained stale after ${retryCount} automatic retries`);
  const nextRetryCount = retryCount + 1;
  await request("POST", `/repos/${repository}/actions/workflows/agent-harness-openshell-upgrade.yml/dispatches`, {
    ref: "main", inputs: {stale_retry_count: String(nextRetryCount)}
  });
  throw Error(`Acceptance became stale; dispatched fresh validation retry ${nextRetryCount}/${MAX_STALE_ACCEPTANCE_RETRIES}`);
}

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
  const release = await getJson(`/repos/ai-openshell/openshell/releases/tags/${OPENSHELL_UPGRADE_RELEASE_TAG}`);
  if (release.draft !== false || release.prerelease !== false || release.tag_name !== OPENSHELL_UPGRADE_RELEASE_TAG)
    throw Error("Expected the pinned published stable OpenShell release tag");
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

export async function resolveValidatedMain(repository, validatedCommit, request) {
  const repo = `/repos/${repository}`;
  const main = await request("GET", `${repo}/git/ref/heads/main`);
  const mainSha = main?.object?.sha;
  if (typeof mainSha !== "string" || !/^[a-f0-9]{40}$/.test(mainSha))
    throw Error("Could not resolve current main commit");
  if (mainSha === validatedCommit) return mainSha;
  const comparison = await request("GET", `${repo}/compare/${validatedCommit}...${mainSha}?per_page=100`);
  if (comparison.status !== "ahead" || comparison.merge_base_commit?.sha !== validatedCommit)
    throw staleAcceptanceError("Main history diverged after acceptance; fresh validation is required");
  if (!Array.isArray(comparison.files) || comparison.files.length >= 100)
    throw staleAcceptanceError("Could not safely inspect all changes on main after acceptance; fresh validation is required");
  const relevant = comparison.files.flatMap(file => [file.filename, file.previous_filename]).filter(file => typeof file === "string" && (
    file.startsWith("frameworks/agent-harness-install/") ||
    [".github/workflows/agent-harness-openshell-hosted.yml",
      ".github/workflows/agent-harness-openshell-upgrade.yml",
      ".github/workflows/agent-harness-openshell.yml"].includes(file)));
  if (relevant.length)
    throw staleAcceptanceError(`Acceptance is stale after main changed: ${relevant.join(", ")}`);
  return mainSha;
}

export function deleteUpgradeBranch(forkRepository, branch, expectedSha, token, execute = spawnSync) {
  if (!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(forkRepository) ||
      !/^automation\/openshell-[A-Za-z0-9.-]+$/.test(branch) || !/^[a-f0-9]{40}$/.test(expectedSha) || !token)
    throw Error("Invalid upgrade branch cleanup metadata");
  const ref = `refs/heads/${branch}`;
  const result = execute("git", ["push", `--force-with-lease=${ref}:${expectedSha}`,
    `https://github.com/${forkRepository}.git`, `:${ref}`], {
    env: {...process.env, GIT_TERMINAL_PROMPT: "0", GIT_CONFIG_COUNT: "1",
      GIT_CONFIG_KEY_0: "http.https://github.com/.extraheader",
      GIT_CONFIG_VALUE_0: `AUTHORIZATION: basic ${Buffer.from(`x-access-token:${token}`).toString("base64")}`},
    encoding: "utf8", timeout: 30000
  });
  if (result.status !== 0 || result.error)
    throw Error("Could not safely remove upgrade branch; manual review required");
}

export async function publishOpenShellUpgrade(input, request, requestFork = request, deleteBranch = deleteUpgradeBranch) {
  const {repository, baseCommit, source, version, checksum, releaseCommit, runId,
    retryCount = 0, testMode = false, candidateCommit,
    branchToken = process.env.BRANCH_GH_TOKEN} = input;
  const forkRepository = input.forkRepository ?? repository;
  if (!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(repository) || !/^[a-f0-9]{40}$/.test(baseCommit) ||
      !/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(forkRepository) ||
      !/^[a-f0-9]{40}$/.test(releaseCommit) || !/^[0-9]+$/.test(runId) ||
      !Number.isInteger(retryCount) || retryCount < 0 || retryCount > MAX_STALE_ACCEPTANCE_RETRIES)
    throw Error("Invalid upgrade metadata");
  if (input.forkRepository !== undefined && forkRepository.toLowerCase() === repository.toLowerCase())
    throw Error("Configured upgrade repository must be a separate fork of upstream");
  if (testMode && (typeof candidateCommit !== "string" || !/^[a-f0-9]{40}$/.test(candidateCommit)))
    throw Error("Invalid publication test candidate commit");
  const updated = candidatePins(source, version, checksum);
  const [forkOwner] = forkRepository.split("/");
  const repo = `/repos/${repository}`;
  const branch = testMode ? `automation/openshell-test-${runId}` : `automation/openshell-${version}`;
  const query = new URLSearchParams({state: "open", head: `${forkOwner}:${branch}`, base: "main"});
  const existing = await request("GET", `${repo}/pulls?${query}`);
  if (!Array.isArray(existing)) throw Error("Invalid pull request response");
  if (existing.length > 1) throw Error("Multiple upgrade PRs require manual review");
  let branchBase;
  try {
    branchBase = await resolveValidatedMain(repository, baseCommit, request);
  } catch (error) {
    if (error.code === "STALE_ACCEPTANCE" && !testMode) await dispatchFreshAcceptance(repository, retryCount, request);
    throw error;
  }
  if (forkRepository !== repository) {
    const fork = await requestFork("GET", `/repos/${forkRepository}`);
    if (fork?.fork !== true || fork.full_name?.toLowerCase() !== forkRepository.toLowerCase() ||
        fork.parent?.full_name?.toLowerCase() !== repository.toLowerCase() ||
        fork.owner?.login?.toLowerCase() !== forkOwner.toLowerCase())
      throw Error("Configured upgrade repository is not a fork of the upstream repository");
  }
  const file = "frameworks/agent-harness-install/scripts/lib/openshell.sh";
  const updatedBytes = Buffer.from(updated);
  const updatedBlob = createHash("sha1").update(`blob ${updatedBytes.length}\0`).update(updatedBytes).digest("hex");
  const existingRef = await requestFork("GET", `/repos/${forkRepository}/git/ref/heads/${branch}`, undefined, true);
  if (existing.length && !existingRef)
    throw Error("Existing upgrade PR has no matching branch; manual review required");
  let pinCommit;
  if (existingRef) {
    pinCommit = existingRef.object?.sha;
    if (typeof pinCommit !== "string" || !/^[a-f0-9]{40}$/.test(pinCommit))
      throw Error("Upgrade branch already exists without an open PR; manual review required");
    let comparisonBase = branchBase;
    if (existing.length) {
      const commit = await requestFork("GET", `/repos/${forkRepository}/git/commits/${pinCommit}`);
      if (!Array.isArray(commit?.parents) || commit.parents.length !== 1 ||
          !/^[a-f0-9]{40}$/.test(commit.parents[0]?.sha ?? ""))
        throw Error("Existing upgrade commit must have exactly one valid parent; manual review required");
      comparisonBase = commit.parents[0].sha;
      await resolveValidatedMain(repository, comparisonBase, request);
    }
    const comparison = await requestFork("GET", `/repos/${forkRepository}/compare/${comparisonBase}...${pinCommit}?per_page=100`);
    const change = comparison.files?.[0];
    if (comparison.status !== "ahead" || comparison.merge_base_commit?.sha !== comparisonBase ||
        comparison.total_commits !== 1 || comparison.files?.length !== 1 || change.filename !== file ||
        change.status !== "modified" || change.sha !== updatedBlob)
      throw Error("Upgrade branch already exists without an open PR; manual review required");
  } else {
    const base = await request("GET", `${repo}/git/commits/${branchBase}`);
    if (typeof base?.tree?.sha !== "string" || !/^[a-f0-9]{40}$/.test(base.tree.sha))
      throw Error("GitHub did not return the validated base tree SHA");
    const tree = await requestFork("POST", `/repos/${forkRepository}/git/trees`, {
      base_tree: base.tree.sha,
      tree: [{path: file, mode: "100644", type: "blob", content: updated}]
    });
    if (typeof tree?.sha !== "string" || !/^[a-f0-9]{40}$/.test(tree.sha))
      throw Error("GitHub did not return the generated pin tree SHA");
    const commit = await requestFork("POST", `/repos/${forkRepository}/git/commits`, {
      message: `chore(agent-harness): upgrade OpenShell to ${version}`,
      tree: tree.sha, parents: [branchBase]
    });
    pinCommit = commit?.sha;
    if (typeof pinCommit !== "string" || !/^[a-f0-9]{40}$/.test(pinCommit))
      throw Error("GitHub did not return the generated pin commit SHA; manual review required");
    await requestFork("POST", `/repos/${forkRepository}/git/refs`, {ref: `refs/heads/${branch}`, sha: pinCommit});
  }
  try {
    await resolveValidatedMain(repository, baseCommit, request);
  } catch (error) {
    if (existingRef)
      throw Error(`${error.message}; existing upgrade branch requires manual review`);
    deleteBranch(forkRepository, branch, pinCommit, branchToken);
    if (error.code === "STALE_ACCEPTANCE" && !testMode) await dispatchFreshAcceptance(repository, retryCount, request);
    throw error;
  }
  const currentRef = await requestFork("GET", `/repos/${forkRepository}/git/ref/heads/${branch}`);
  if (currentRef?.object?.sha !== pinCommit)
    throw Error("Upgrade branch changed after validation; manual review required");
  const verifyPull = async (pull, requireDraft = false) => {
    if (!pull?.html_url || pull.head?.sha !== pinCommit || ((testMode || requireDraft) && pull.draft !== true))
      throw Error("Pull request head differs from the validated pin commit; manual review required");
    const ref = await requestFork("GET", `/repos/${forkRepository}/git/ref/heads/${branch}`);
    if (ref?.object?.sha !== pinCommit)
      throw Error("Upgrade branch changed after validation; manual review required");
    return pull.html_url;
  };
  if (existing.length) return {existing: true, url: await verifyPull(existing[0])};
  const body = [
    `Updates the OpenShell version and installer SHA-256 to ${version}.`, "",
    testMode ? `- Workflow base commit: ${baseCommit}` : `- Validated AHI commit: ${baseCommit}`,
    ...(testMode ? [`- Publisher candidate commit: ${candidateCommit}`] : []),
    `- Upgrade branch repository: ${forkRepository}`,
    `- Upgrade branch base: ${branchBase}`,
    `- Validated pin commit: ${pinCommit}`,
    `- OpenShell release commit: ${releaseCommit}`,
    `- Installer SHA-256: ${checksum}`,
    ...(testMode ? ["", "This is a draft publication test only. Do not merge this PR."] : [
      `- Passing live acceptance and artifacts: https://github.com/${repository}/actions/runs/${runId}`, "",
      "The installer checksum is derived from the upstream release commit, not independently authenticated.",
      "Review upstream provenance, release notes, compatibility and version-specific documentation before merging.",
      "GitHub Actions PR checks and repository review requirements still apply."
    ])
  ].join("\n");
  const pendingBody = "Publication is pending verification. Do not mark this draft ready until its pin commit and acceptance evidence have been verified.";
  let pr;
  let reconciled = false;
  try {
    pr = await request("POST", `${repo}/pulls`, {
      title: testMode ? `[test] OpenShell publication check ${runId}` : `chore(agent-harness): upgrade OpenShell to ${version}`,
      head: `${forkOwner}:${branch}`, base: "main", body: testMode ? body : pendingBody, draft: true
    });
  } catch (error) {
    const matching = await request("GET", `${repo}/pulls?${query}`);
    if (!Array.isArray(matching) || matching.length !== 1) throw error;
    pr = matching[0];
    reconciled = true;
  }
  let url = await verifyPull(pr, true);
  if (!testMode) {
    if (!Number.isSafeInteger(pr.number) || pr.number <= 0)
      throw Error("Pull request number missing; manual review required");
    const updatedPull = await request("PATCH", `${repo}/pulls/${pr.number}`, {body});
    if (updatedPull?.body !== body)
      throw Error("Pull request evidence update not confirmed; manual review required");
    url = await verifyPull(updatedPull, true);
  }
  return {existing: reconciled, url};
}

export function createUpgradeBranchRequest(repository, branchToken, upstreamRequest, request = githubRequest) {
  const repo = `/repos/${repository}`;
  const branchPattern = /^automation\/openshell-[A-Za-z0-9.-]+$/;
  return (method, resource, body, allowMissing) => {
    if (method === "GET") return upstreamRequest(method, resource, body, allowMissing);
    if (method === "POST" && resource === `${repo}/git/trees` &&
        /^[a-f0-9]{40}$/.test(body?.base_tree ?? "") && Array.isArray(body?.tree) && body.tree.length === 1 &&
        body.tree[0]?.path === "frameworks/agent-harness-install/scripts/lib/openshell.sh" &&
        body.tree[0]?.mode === "100644" && body.tree[0]?.type === "blob" && typeof body.tree[0]?.content === "string")
      return request(method, resource, body, allowMissing, branchToken);
    if (method === "POST" && resource === `${repo}/git/commits` &&
        /^[a-f0-9]{40}$/.test(body?.tree ?? "") && Array.isArray(body?.parents) && body.parents.length === 1 &&
        /^[a-f0-9]{40}$/.test(body.parents[0]) &&
        /^chore\(agent-harness\): upgrade OpenShell to [A-Za-z0-9.-]+$/.test(body?.message ?? ""))
      return request(method, resource, body, allowMissing, branchToken);
    if (method === "POST" && resource === `${repo}/git/refs` &&
        typeof body?.ref === "string" && body.ref.startsWith("refs/heads/") &&
        branchPattern.test(body.ref.slice("refs/heads/".length)) &&
        /^[a-f0-9]{40}$/.test(body?.sha ?? ""))
      return request(method, resource, body, allowMissing, branchToken);
    throw Error("Unexpected branch write request");
  };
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

export async function githubRequest(method, resource, body, allowMissing = false, token = process.env.GH_TOKEN) {
  if (method !== "GET" && !token) throw Error("GitHub token is required for write operations");
  const response = await fetch(`https://api.github.com${resource}`, {
    method,
    headers: githubHeaders(token),
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: AbortSignal.timeout(30000)
  });
  if (allowMissing && response.status === 404) return null;
  if (response.status === 204) return null;
  if (!response.ok) {
    const errorBody = typeof response.json === "function" ? await response.json().catch(() => null) : null;
    const details = [
      errorBody?.message,
      ...(Array.isArray(errorBody?.errors) ? errorBody.errors.map(item => typeof item === "string" ? item :
        [item.resource, item.field, item.code, item.message].filter(value => typeof value === "string").join(" ")) : [])
    ].filter(value => typeof value === "string" && value.length > 0).join("; ").replace(/\s+/g, " ").slice(0, 500);
    throw Error(`GitHub API ${method} ${resource.split("?")[0]} failed: ${response.status}${details ? `: ${details}` : ""}`);
  }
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
    "## GitHub-hosted OpenShell live validation", "",
    `**Result: ${success ? "passed" : "failed or incomplete"}.** ${acceptance}.`, "",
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
    const upstreamToken = process.env.UPSTREAM_GH_TOKEN ?? process.env.GH_TOKEN;
    const branchToken = process.env.BRANCH_GH_TOKEN;
    delete process.env.BRANCH_GH_TOKEN;
    if (!branchToken)
      throw Error("BRANCH_GH_TOKEN must be configured");
    const upstreamRequest = (method, resource, body, allowMissing) =>
      githubRequest(method, resource, body, allowMissing, upstreamToken);
    const branchRequest = createUpgradeBranchRequest(process.env.GITHUB_REPOSITORY, branchToken, upstreamRequest);
    const result = await publishOpenShellUpgrade({
      repository: process.env.GITHUB_REPOSITORY, baseCommit: process.env.GITHUB_SHA, branchToken,
      source: fs.readFileSync(args[0], "utf8"), version: process.env.CANDIDATE_VERSION,
      checksum: process.env.CANDIDATE_CHECKSUM, releaseCommit: process.env.CANDIDATE_RELEASE_COMMIT,
      runId: process.env.GITHUB_RUN_ID, retryCount: Number(process.env.STALE_RETRY_COUNT ?? "0")
    }, upstreamRequest, branchRequest);
    console.log(`${result.existing ? "Existing" : "Created"} upgrade PR: ${result.url}`);
  }
  else if (operation === "open-pr-test" && args.length === 2) {
    const upstreamToken = process.env.UPSTREAM_GH_TOKEN ?? process.env.GH_TOKEN;
    const branchToken = process.env.BRANCH_GH_TOKEN;
    delete process.env.BRANCH_GH_TOKEN;
    if (!branchToken)
      throw Error("BRANCH_GH_TOKEN must be configured");
    const upstreamRequest = (method, resource, body, allowMissing) =>
      githubRequest(method, resource, body, allowMissing, upstreamToken);
    const branchRequest = createUpgradeBranchRequest(process.env.GITHUB_REPOSITORY, branchToken, upstreamRequest);
    const result = await publishOpenShellUpgrade({
      repository: process.env.GITHUB_REPOSITORY, baseCommit: process.env.GITHUB_SHA, branchToken,
      source: fs.readFileSync(args[0], "utf8"), version: process.env.CANDIDATE_VERSION,
      checksum: process.env.CANDIDATE_CHECKSUM, releaseCommit: process.env.CANDIDATE_RELEASE_COMMIT,
      runId: process.env.GITHUB_RUN_ID, retryCount: 0, testMode: true, candidateCommit: args[1]
    }, upstreamRequest, branchRequest);
    console.log(`${result.existing ? "Existing" : "Created"} test draft PR: ${result.url}`);
  }
  else if (operation === "candidate" && args.length === 3)
    fs.writeFileSync(args[2], candidatePins(fs.readFileSync(args[2], "utf8"), args[0], args[1]));
  else if (operation === "cleanup" && args.length === 1)
    process.exitCode = retryAcceptanceCleanup(args[0]);
  else if (operation === "run" && args[2] === "--")
    process.exitCode = await runStage(args[0], args[1], args[3], args.slice(4));
  else if (operation === "summary" && args.length === 1) {
    const {success, markdown} = buildSummary(args[0], JSON.parse(process.env.HOSTED_STEP_OUTCOMES ?? "{}"));
    console.log(markdown);
    if (process.env.GITHUB_STEP_SUMMARY) fs.appendFileSync(process.env.GITHUB_STEP_SUMMARY, markdown);
    process.exitCode = success ? 0 : 1;
  } else throw Error("Usage: hosted-openshell-report.mjs metadata|summary <directory> OR cleanup <acceptance-state-name> OR run <stage> <directory> -- <executable> [args]");
}