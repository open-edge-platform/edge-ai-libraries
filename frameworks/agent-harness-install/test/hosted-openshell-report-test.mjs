// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import {createHash} from "node:crypto";
import {spawnSync} from "node:child_process";
import {fileURLToPath} from "node:url";
import {buildSummary, candidatePins, createUpgradeBranchRequest, deleteUpgradeBranch, discoverOpenShellRelease, githubHeaders, githubRequest, publishOpenShellUpgrade, resolveValidatedMain, retryAcceptanceCleanup, runStage, stages, writeDiscoveryOutput} from "./hosted-openshell-report.mjs";

test("GitHub public-read headers omit Authorization without a token", () => {
  assert.equal(Object.hasOwn(githubHeaders(undefined), "Authorization"), false);
  assert.equal(githubHeaders("test-token").Authorization, "Bearer test-token");
});

test("upgrade workflow separates PR and branch credentials", () => {
  const workflow = fs.readFileSync(new URL("../../../.github/workflows/agent-harness-openshell-upgrade.yml", import.meta.url), "utf8");
  const match = /^  upgrade:\r?$/m.exec(workflow);
  assert.ok(match);
  const publisher = workflow.slice(match.index);
  const assertJobCondition = source => {
    const condition = /^    if: >-\r?\n((?:      .+\r?\n)+)/m.exec(source);
    assert.ok(condition, "upgrade job condition missing");
    assert.equal(condition[1].trim().replace(/\s+/g, " "), [
      "github.event_name != 'pull_request' && github.ref == 'refs/heads/main' &&",
      "github.repository == 'open-edge-platform/edge-ai-libraries' &&",
      "needs.discovery.outputs.available == 'true' && needs.acceptance.result == 'success'"
    ].join(" "));
  };
  assertJobCondition(publisher);
  assert.throws(() => assertJobCondition(publisher.replace("&&", "||")));
  assert.throws(() => assertJobCondition(publisher.replace("needs.discovery.outputs.available == 'true' &&", "")));
  assert.match(publisher, /permissions:\s*\n\s*contents: read\s*\n\s*pull-requests: write\s*\n\s*actions: write/);
  assert.match(publisher, /UPSTREAM_GH_TOKEN: \$\{\{ github\.token \}\}/);
  assert.ok(publisher.includes("BRANCH_GH_TOKEN: ${{ secrets.SIV_USER_TOKEN_GH }}"));
  assert.equal((publisher.match(/secrets\.SIV_USER_TOKEN_GH/g) ?? []).length, 1);
  assert.doesNotMatch(publisher, /OPENSHELL_UPGRADE_FORK_OWNER|OPENSHELL_UPGRADE_FORK_REPO/);
  assert.match(publisher, /SIV_USER_TOKEN_GH must be configured/);
  assert.doesNotMatch(publisher, /create-github-app-token|OPENSHELL_UPGRADE_APP_/);
});

test("upgrade and hosted workflows have Agent Harness code owners", () => {
  const codeowners = fs.readFileSync(new URL("../../../.github/CODEOWNERS", import.meta.url), "utf8");
  for (const name of ["agent-harness-openshell-upgrade.yml", "agent-harness-openshell-hosted.yml"]) {
    const line = codeowners.split(/\r?\n/).find(entry => entry.startsWith(`/.github/workflows/${name} `));
    assert.ok(line, `${name} must have explicit code owners`);
    for (const owner of ["@vinayg-intel", "@bharagha", "@shahmitu"]) assert.ok(line.split(/\s+/).includes(owner));
  }
});

test("GitHub discovery supports tokenless reads and reports HTTP and write-token errors clearly", async () => {
  const previousFetch = globalThis.fetch;
  const previousToken = process.env.GH_TOKEN;
  const requests = [];
  delete process.env.GH_TOKEN;
  globalThis.fetch = async (url, options) => {
    requests.push({url, options});
    return {ok: true, status: 200, json: async () => ({tag_name: "v0.1.10"})};
  };
  try {
    assert.deepEqual(await githubRequest("GET", "/repos/ai-openshell/openshell/releases/latest"), {tag_name: "v0.1.10"});
    assert.equal(Object.hasOwn(requests[0].options.headers, "Authorization"), false);
    await assert.rejects(githubRequest("POST", "/repos/example/repo/pulls", {}), /GitHub token is required/);
    globalThis.fetch = async () => ({ok: false, status: 403});
    await assert.rejects(githubRequest("GET", "/repos/ai-openshell/openshell/releases/latest"), /GitHub API GET .* failed: 403/);
    process.env.GH_TOKEN = "test-token";
    globalThis.fetch = async () => ({ok: false, status: 422, json: async () => ({message: "Validation Failed",
      errors: [{resource: "Reference", code: "already_exists"}]})});
    await assert.rejects(githubRequest("POST", "/repos/example/repo/git/refs", {}),
      /failed: 422: Validation Failed; Reference already_exists/);
    globalThis.fetch = async (url, options) => {
      requests.push({url, options});
      return {ok: true, status: 201, json: async () => ({created: true})};
    };
    assert.deepEqual(await githubRequest("POST", "/repos/example/repo/git/refs", {}, false, "app-token"), {created: true});
    assert.equal(requests.at(-1).options.headers.Authorization, "Bearer app-token");
  } finally {
    globalThis.fetch = previousFetch;
    if (previousToken === undefined) delete process.env.GH_TOKEN;
    else process.env.GH_TOKEN = previousToken;
  }
});

test("release discovery selects the pinned stable version and hashes its immutable installer", async () => {
  const source = 'HARNESS_OPENSHELL_VERSION="0.1.5"\nHARNESS_OPENSHELL_INSTALL_SHA256="old"\n';
  const calls = [];
  const result = await discoverOpenShellRelease(source, {
    getJson: async url => {
      calls.push(url);
      return url.endsWith("/releases/tags/v0.1.12") ? {tag_name: "v0.1.12", draft: false, prerelease: false} : {sha: "a".repeat(40)};
    },
    getBytes: async url => { calls.push(url); return Buffer.from("installer"); }
  });
  assert.equal(result.available, true);
  assert.equal(result.version, "0.1.12");
  assert.equal(result.releaseCommit, "a".repeat(40));
  assert.match(result.checksum, /^[a-f0-9]{64}$/);
  assert.equal(calls[0], "/repos/ai-openshell/openshell/releases/tags/v0.1.12");
  assert.equal(calls[2], `https://raw.githubusercontent.com/ai-openshell/openshell/${"a".repeat(40)}/install.sh`);
  const installer = fs.readFileSync(new URL("../scripts/lib/openshell.sh", import.meta.url), "utf8");
  assert.match(installer, /https:\/\/raw\.githubusercontent\.com\/ai-openshell\/openshell\/v\$\{HARNESS_OPENSHELL_VERSION\}\/install\.sh/);
});

test("release discovery skips current and newer installed versions and rejects unsafe releases", async () => {
  const source = version => `HARNESS_OPENSHELL_VERSION="${version}"\nHARNESS_OPENSHELL_INSTALL_SHA256="old"\n`;
  const run = (version, release) => discoverOpenShellRelease(source(version), {
    getJson: async () => release,
    getBytes: async () => assert.fail("Installer must not be fetched")
  });
  for (const version of ["0.1.12", "0.1.13", "0.2.0"])
    assert.equal((await run(version, {tag_name: "v0.1.12", draft: false, prerelease: false})).available, false);
  for (const release of [
    {tag_name: "v0.1.12-rc.1", draft: false, prerelease: false},
    {tag_name: "v0.1.12", draft: false, prerelease: true},
    {tag_name: "v0.1.12", draft: true, prerelease: false},
    {tag_name: "v0.1.13", draft: false, prerelease: false},
    {tag_name: "v0.1.12\nINJECTED=1", draft: false, prerelease: false}
  ]) await assert.rejects(run("0.1.5", release));
});

function upgradeFixture() {
  return {repository: "example/repo", baseCommit: "a".repeat(40), releaseCommit: "b".repeat(40),
    source: 'HARNESS_OPENSHELL_VERSION="0.1.5"\nHARNESS_OPENSHELL_INSTALL_SHA256="old"\n',
    version: "0.1.10", checksum: "c".repeat(64), runId: "123"};
}

function atomicGitFixture(method, resource, calls, pinCommit = "c".repeat(40)) {
  if (method === "GET" && /\/git\/commits\/[a-f0-9]{40}$/.test(resource))
    return {tree: {sha: "e".repeat(40)}};
  if (method === "POST" && resource.endsWith("/git/trees")) return {sha: "f".repeat(40)};
  if (method === "POST" && resource.endsWith("/git/commits")) return {sha: pinCommit};
  if (method === "POST" && resource.endsWith("/git/refs")) return {object: {sha: pinCommit}};
  if (method === "GET" && resource.includes("/git/ref/heads/automation/"))
    return calls.some(call => call.method === "POST" && call.resource.endsWith("/git/refs"))
      ? {object: {sha: pinCommit}} : null;
  return undefined;
}

function draftPullFixture(method, resource, body, pinCommit = "c".repeat(40)) {
  if ((method === "POST" && resource.endsWith("/pulls")) ||
      (method === "PATCH" && resource.endsWith("/pulls/12")))
    return {number: 12, html_url: "https://github.com/example/repo/pull/12", draft: true,
      head: {sha: pinCommit}, body: body.body};
  return undefined;
}

test("upgrade publisher CLI rejects a missing branch token before network access", () => {
  const script = fileURLToPath(new URL("./hosted-openshell-report.mjs", import.meta.url));
  const source = fileURLToPath(new URL("../scripts/lib/openshell.sh", import.meta.url));
  const result = spawnSync(process.execPath, [script, "open-pr", source], {
    env: {...process.env, GH_TOKEN: "fixture-upstream-token", BRANCH_GH_TOKEN: ""},
    encoding: "utf8", timeout: 5000
  });
  assert.notEqual(result.status, 0);
  assert.match(result.stderr, /BRANCH_GH_TOKEN must be configured/);
  assert.doesNotMatch(result.stderr, /GitHub API/);
});

test("upgrade branch requests limit privileged writes to the automation branch and pin file", () => {
  const writes = [], reads = [];
  const branchRequest = createUpgradeBranchRequest("example/repo", "fixture-branch-token",
    (...args) => reads.push(args), (...args) => writes.push(args));
  const refs = "/repos/example/repo/git/refs";
  const trees = "/repos/example/repo/git/trees", commits = "/repos/example/repo/git/commits";
  const branch = "automation/openshell-0.1.10";
  const tree = {base_tree: "a".repeat(40), tree: [{path: "frameworks/agent-harness-install/scripts/lib/openshell.sh",
    mode: "100644", type: "blob", content: "fixture"}]};
  const commit = {tree: "b".repeat(40), parents: ["a".repeat(40)],
    message: "chore(agent-harness): upgrade OpenShell to 0.1.10"};
  branchRequest("GET", `${refs}/heads/${branch}`, undefined, true);
  branchRequest("POST", trees, tree);
  branchRequest("POST", commits, commit);
  branchRequest("POST", refs, {ref: `refs/heads/${branch}`, sha: "a".repeat(40)});
  assert.equal(reads.length, 1);
  assert.equal(writes.length, 3);
  for (const write of writes) assert.equal(write[4], "fixture-branch-token");
  for (const [method, resource, body] of [
    ["POST", refs, {ref: "refs/heads/main"}],
    ["POST", refs, {ref: "refs/heads/automation/openshell-0.1.10/other"}],
    ["POST", "/repos/other/repo/git/refs", {ref: `refs/heads/${branch}`}],
    ["POST", refs, {ref: `refs/heads/${branch}`, sha: "not-a-commit"}],
    ["POST", trees, {...tree, tree: [{...tree.tree[0], path: "README.md"}]}],
    ["POST", commits, {...commit, parents: []}],
    ["PUT", "/repos/example/repo/contents/README.md", {branch}],
    ["DELETE", refs, {ref: `refs/heads/${branch}`}]
  ]) assert.throws(() => branchRequest(method, resource, body), /Unexpected branch write request/);
  assert.equal(writes.length, 3);
});

test("upgrade publisher CLI uses separate credentials for upstream branch and PR operations", () => {
  const script = fileURLToPath(new URL("./hosted-openshell-report.mjs", import.meta.url));
  const source = fileURLToPath(new URL("../scripts/lib/openshell.sh", import.meta.url));
  const mock = `
    import {pathToFileURL} from "node:url";
    const script = process.argv[1], source = process.argv[2];
    let branchWrites = 0, pullWrites = 0, branchCreated = false;
    globalThis.fetch = async (url, options) => {
      const path = new URL(url).pathname;
      const isBranchWrite = options.method !== "GET" &&
        (path.endsWith("/git/refs") || path.endsWith("/git/trees") || path.endsWith("/git/commits"));
      const expected = isBranchWrite ? "Bearer fixture-branch-token" : "Bearer fixture-upstream-token";
      if (options.headers.Authorization !== expected) throw Error("Wrong credential for " + path);
      if (process.env.BRANCH_GH_TOKEN !== undefined) throw Error("Branch token remains in process environment");
      if (path.endsWith("/git/ref/heads/main"))
        return Response.json({object: {sha: "a".repeat(40)}});
      if (path.includes("/git/ref/heads/automation/"))
        return branchCreated ? Response.json({object: {sha: "d".repeat(40)}}) : new Response(null, {status: 404});
      if (path.endsWith("/git/commits/" + "a".repeat(40))) return Response.json({tree: {sha: "b".repeat(40)}});
      if (path.endsWith("/git/trees")) { branchWrites++; return Response.json({sha: "c".repeat(40)}); }
      if (path.endsWith("/git/commits")) { branchWrites++; return Response.json({sha: "d".repeat(40)}); }
      if (path.endsWith("/git/refs")) { branchWrites++; branchCreated = true; return Response.json({}); }
      if (path.endsWith("/pulls") && options.method === "GET") return Response.json([]);
      if (path.endsWith("/pulls") && options.method === "POST") {
        pullWrites++;
        const body = JSON.parse(options.body);
        if (body.head !== "example:automation/openshell-0.1.10" || body.base !== "main" || body.draft !== true)
          throw Error("Unexpected pull request target");
        return Response.json({number: 12, html_url: "https://github.com/example/repo/pull/12", draft: true, head: {sha: "d".repeat(40)}});
      }
      if (path.endsWith("/pulls/12") && options.method === "PATCH") {
        pullWrites++;
        return Response.json({number: 12, html_url: "https://github.com/example/repo/pull/12", draft: true,
          head: {sha: "d".repeat(40)}, body: JSON.parse(options.body).body});
      }
      throw Error("Unexpected request: " + options.method + " " + path);
    };
    process.argv = [process.execPath, script, "open-pr", source];
    await import(pathToFileURL(script).href);
    if (branchWrites !== 3 || pullWrites !== 2) throw Error("Publication was incomplete");
  `;
  const result = spawnSync(process.execPath, ["--input-type=module", "-e", mock, script, source], {
    env: {...process.env, GITHUB_REPOSITORY: "example/repo", GITHUB_SHA: "a".repeat(40),
      GITHUB_RUN_ID: "123", CANDIDATE_VERSION: "0.1.10", CANDIDATE_CHECKSUM: "c".repeat(64),
      CANDIDATE_RELEASE_COMMIT: "b".repeat(40), UPSTREAM_GH_TOKEN: "fixture-upstream-token",
      BRANCH_GH_TOKEN: "fixture-branch-token"}, encoding: "utf8", timeout: 5000
  });
  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /Created upgrade PR: https:\/\/github\.com\/example\/repo\/pull\/12/);
});

test("test publisher CLI retains the branch credential for stale cleanup", context => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "openshell-test-cleanup-"));
  context.after(() => fs.rmSync(directory, {recursive: true, force: true}));
  const script = fileURLToPath(new URL("./hosted-openshell-report.mjs", import.meta.url));
  const source = fileURLToPath(new URL("../scripts/lib/openshell.sh", import.meta.url));
  const output = path.join(directory, "git-args");
  const auth = Buffer.from("x-access-token:fixture-branch-token").toString("base64");
  fs.writeFileSync(path.join(directory, "git"), `#!/bin/sh\ntest "$GIT_CONFIG_VALUE_0" = "AUTHORIZATION: basic ${auth}" || exit 9\nprintf '%s\\n' "$@" > "$CLEANUP_ARGS_FILE"\n`, {mode: 0o755});
  const mock = `
    import {pathToFileURL} from "node:url";
    const script = process.argv[1], source = process.argv[2];
    let mainReads = 0;
    globalThis.fetch = async (url, options) => {
      const request = new URL(url);
      const path = request.pathname;
      if (process.env.BRANCH_GH_TOKEN !== undefined) throw Error("Branch token remains in process environment");
      if (path.endsWith("/pulls") && options.method === "GET") return Response.json([]);
      if (path.endsWith("/git/ref/heads/main"))
        return Response.json({object: {sha: (++mainReads === 1 ? "a" : "e").repeat(40)}});
      if (path.includes("/git/ref/heads/automation/")) return new Response(null, {status: 404});
      if (path.includes("/compare/")) return Response.json({status: "ahead", merge_base_commit: {sha: "a".repeat(40)},
        files: [{filename: "frameworks/agent-harness-install/scripts/lib/openshell.sh"}]});
      if (path.endsWith("/git/commits/" + "a".repeat(40))) return Response.json({tree: {sha: "b".repeat(40)}});
      if (path.endsWith("/git/trees")) return Response.json({sha: "c".repeat(40)});
      if (path.endsWith("/git/commits")) return Response.json({sha: "d".repeat(40)});
      if (path.endsWith("/git/refs")) return Response.json({});
      throw Error("Unexpected request: " + options.method + " " + path);
    };
    process.argv = [process.execPath, script, "open-pr-test", source, "f".repeat(40)];
    await import(pathToFileURL(script).href);
  `;
  const result = spawnSync(process.execPath, ["--input-type=module", "-e", mock, script, source], {
    env: {...process.env, PATH: `${directory}${path.delimiter}${process.env.PATH}`, CLEANUP_ARGS_FILE: output,
      GITHUB_REPOSITORY: "example/repo", GITHUB_SHA: "a".repeat(40), GITHUB_RUN_ID: "123",
      CANDIDATE_VERSION: "0.1.10", CANDIDATE_CHECKSUM: "c".repeat(64),
      CANDIDATE_RELEASE_COMMIT: "b".repeat(40), UPSTREAM_GH_TOKEN: "fixture-upstream-token",
      BRANCH_GH_TOKEN: "fixture-branch-token"}, encoding: "utf8", timeout: 5000
  });
  assert.notEqual(result.status, 0);
  assert.match(result.stderr, /Acceptance is stale/);
  assert.doesNotMatch(result.stderr, /Invalid upgrade branch cleanup metadata|fixture-branch-token/);
  const args = fs.readFileSync(output, "utf8");
  assert.match(args, new RegExp(`--force-with-lease=refs/heads/automation/openshell-test-123:${"d".repeat(40)}`));
  assert.doesNotMatch(args, /fixture-branch-token/);
});

test("upgrade publisher rejects upstream as an explicitly configured fork", async () => {
  for (const forkRepository of ["example/repo", "EXAMPLE/REPO"]) {
    const calls = [];
    await assert.rejects(publishOpenShellUpgrade({...upgradeFixture(), forkRepository}, async (...args) => {
      calls.push(args);
      return [];
    }), /must be a separate fork/);
    assert.deepEqual(calls, []);
  }
});

test("validated main advances across unrelated commits", async () => {
  const baseCommit = "a".repeat(40), currentCommit = "d".repeat(40);
  const calls = [];
  const result = await resolveValidatedMain("example/repo", baseCommit, async (method, resource) => {
    calls.push(resource);
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: currentCommit}};
    return {status: "ahead", merge_base_commit: {sha: baseCommit}, files: [{filename: "README.md"}]};
  });
  assert.equal(result, currentCommit);
  assert.ok(calls.some(resource => resource.includes("/compare/")));
});

test("validated main rejects AHI and workflow changes after acceptance", async () => {
  const baseCommit = "a".repeat(40), currentCommit = "d".repeat(40);
  for (const filename of ["frameworks/agent-harness-install/README.md", ".github/workflows/agent-harness-openshell-hosted.yml"])
    await assert.rejects(resolveValidatedMain("example/repo", baseCommit, async (method, resource) =>
      resource.endsWith("/git/ref/heads/main") ? {object: {sha: currentCommit}} :
        {status: "ahead", merge_base_commit: {sha: baseCommit}, files: [{filename}]}), /Acceptance is stale/);
});

test("validated main rejects relevant files renamed outside monitored paths", async () => {
  const baseCommit = "a".repeat(40), currentCommit = "d".repeat(40);
  for (const previous_filename of ["frameworks/agent-harness-install/README.md", ".github/workflows/agent-harness-openshell-hosted.yml"])
    await assert.rejects(resolveValidatedMain("example/repo", baseCommit, async (method, resource) =>
      resource.endsWith("/git/ref/heads/main") ? {object: {sha: currentCommit}} :
        {status: "ahead", merge_base_commit: {sha: baseCommit}, files: [{filename: "moved-file", previous_filename}]}), /Acceptance is stale/);
});

test("upgrade publisher dispatches fresh acceptance when main changed relevant files", async () => {
  const input = upgradeFixture();
  const calls = [];
  await assert.rejects(publishOpenShellUpgrade(input, async (method, resource, body) => {
    calls.push({method, resource, body});
    if (resource.includes("/pulls?")) return [];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: "d".repeat(40)}};
    if (resource.includes("/compare/")) return {status: "ahead", merge_base_commit: {sha: input.baseCommit},
      files: [{filename: "frameworks/agent-harness-install/scripts/lib/agents.sh"}]};
    if (resource.endsWith("/dispatches")) return null;
    return null;
  }), /dispatched fresh validation retry 1\/2/);
  assert.equal(calls.some(call => call.method === "POST" && call.resource.endsWith("/git/refs")), false);
  assert.deepEqual(calls.find(call => call.method === "POST" && call.resource.endsWith("/dispatches")).body,
    {ref: "main", inputs: {stale_retry_count: "1"}});
});

test("upgrade publisher reuses an existing open PR without writing a branch", async () => {
  const input = upgradeFixture(), pinCommit = "d".repeat(40), calls = [];
  const updated = Buffer.from(candidatePins(input.source, input.version, input.checksum));
  const sha = createHash("sha1").update(`blob ${updated.length}\0`).update(updated).digest("hex");
  const result = await publishOpenShellUpgrade(input, async (method, resource) => {
    calls.push({method, resource});
    if (resource.includes("/pulls?"))
      return [{html_url: "https://github.com/example/repo/pull/12", head: {sha: pinCommit}}];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    if (resource.includes("/git/ref/heads/automation/")) return {object: {sha: pinCommit}};
    if (resource.endsWith(`/git/commits/${pinCommit}`)) return {parents: [{sha: input.baseCommit}]};
    if (resource.includes("/compare/")) return {status: "ahead", merge_base_commit: {sha: input.baseCommit},
      total_commits: 1, files: [{filename: "frameworks/agent-harness-install/scripts/lib/openshell.sh", status: "modified", sha}]};
    throw Error(`Unexpected request: ${method} ${resource}`);
  });
  assert.deepEqual(result, {existing: true, url: "https://github.com/example/repo/pull/12"});
  assert.equal(calls.some(call => call.method !== "GET"), false);
});

test("upgrade publisher reuses an open PR after unrelated main changes", async () => {
  const input = upgradeFixture(), parent = "b".repeat(40), pinCommit = "d".repeat(40), calls = [];
  const updated = Buffer.from(candidatePins(input.source, input.version, input.checksum));
  const sha = createHash("sha1").update(`blob ${updated.length}\0`).update(updated).digest("hex");
  const result = await publishOpenShellUpgrade(input, async (method, resource) => {
    calls.push({method, resource});
    if (resource.includes("/pulls?")) return [{html_url: "https://github.com/example/repo/pull/12", head: {sha: pinCommit}}];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    if (resource.includes("/git/ref/heads/automation/")) return {object: {sha: pinCommit}};
    if (resource.endsWith(`/git/commits/${pinCommit}`)) return {parents: [{sha: parent}]};
    if (resource.includes(`/compare/${parent}...${input.baseCommit}`))
      return {status: "ahead", merge_base_commit: {sha: parent}, files: [{filename: "README.md"}]};
    if (resource.includes(`/compare/${parent}...${pinCommit}`))
      return {status: "ahead", merge_base_commit: {sha: parent}, total_commits: 1,
        files: [{filename: "frameworks/agent-harness-install/scripts/lib/openshell.sh", status: "modified", sha}]};
    throw Error(`Unexpected request: ${method} ${resource}`);
  });
  assert.deepEqual(result, {existing: true, url: "https://github.com/example/repo/pull/12"});
  assert.equal(calls.some(call => call.method !== "GET"), false);
});

test("upgrade publisher rejects an existing PR with a stale or invalid parent", async () => {
  const input = upgradeFixture(), parent = "b".repeat(40), pinCommit = "d".repeat(40);
  for (const scenario of ["stale", "missing", "multiple"]) {
    const calls = [];
    await assert.rejects(publishOpenShellUpgrade(input, async (method, resource) => {
      calls.push({method, resource});
      if (resource.includes("/pulls?")) return [{html_url: "https://github.com/example/repo/pull/12", head: {sha: pinCommit}}];
      if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
      if (resource.includes("/git/ref/heads/automation/")) return {object: {sha: pinCommit}};
      if (resource.endsWith(`/git/commits/${pinCommit}`)) return {parents: scenario === "missing" ? [] :
        scenario === "multiple" ? [{sha: parent}, {sha: parent}] : [{sha: parent}]};
      if (resource.includes(`/compare/${parent}...${input.baseCommit}`))
        return {status: "ahead", merge_base_commit: {sha: parent}, files: [{filename: "frameworks/agent-harness-install/scripts/lib/openshell.sh"}]};
      throw Error(`Unexpected request: ${method} ${resource}`);
    }), /Acceptance is stale|exactly one valid parent/, scenario);
    assert.equal(calls.some(call => call.method !== "GET"), false, scenario);
  }
});

test("upgrade publisher refuses an orphan branch without overwriting it", async () => {
  const input = upgradeFixture();
  const calls = [];
  await assert.rejects(publishOpenShellUpgrade(input, async (method, resource, body) => {
    calls.push({method, resource, body});
    if (resource.includes("/pulls?")) return [];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    return {object: {sha: "d".repeat(40)}};
  }), /branch already exists/);
  assert.equal(calls.some(call => call.method === "POST"), false);
});

test("upgrade publisher resumes an orphan with exactly the expected pin commit", async () => {
  const input = upgradeFixture(), pinCommit = "d".repeat(40), calls = [];
  const updated = Buffer.from(candidatePins(input.source, input.version, input.checksum));
  const sha = createHash("sha1").update(`blob ${updated.length}\0`).update(updated).digest("hex");
  const result = await publishOpenShellUpgrade(input, async (method, resource, body) => {
    calls.push({method, resource, body});
    if (resource.includes("/pulls?")) return [];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    if (resource.includes("/git/ref/heads/automation/")) return {object: {sha: pinCommit}};
    if (resource.includes("/compare/")) return {status: "ahead", merge_base_commit: {sha: input.baseCommit},
      total_commits: 1, files: [{filename: "frameworks/agent-harness-install/scripts/lib/openshell.sh", status: "modified", sha}]};
    const pull = draftPullFixture(method, resource, body, pinCommit);
    if (pull !== undefined) return pull;
    return {};
  });
  assert.deepEqual(result, {existing: false, url: "https://github.com/example/repo/pull/12"});
  assert.equal(calls.some(call => call.method === "PUT" || call.resource.endsWith("/git/refs")), false);
});

test("upgrade publisher refuses an orphan with different pin contents", async () => {
  const input = upgradeFixture(), calls = [];
  await assert.rejects(publishOpenShellUpgrade(input, async (method, resource) => {
    calls.push({method, resource});
    if (resource.includes("/pulls?")) return [];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    if (resource.includes("/git/ref/heads/automation/")) return {object: {sha: "d".repeat(40)}};
    if (resource.includes("/compare/")) return {status: "ahead", merge_base_commit: {sha: input.baseCommit},
      total_commits: 1, files: [{filename: "frameworks/agent-harness-install/scripts/lib/openshell.sh",
        status: "modified", sha: "e".repeat(40)}]};
    return {};
  }), /manual review required/);
  assert.equal(calls.some(call => call.method === "POST" || call.method === "PUT" || call.method === "DELETE"), false);
});

test("upgrade publisher constructs pin commit before creating its branch", async () => {
  const input = upgradeFixture();
  const baseTree = "d".repeat(40), pinTree = "e".repeat(40), pinCommit = "f".repeat(40);
  let commitCreated = false, branchCreated = false;
  const result = await publishOpenShellUpgrade(input, async (method, resource, body) => {
    if (resource.includes("/pulls?")) return [];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    if (resource.includes("/git/ref/heads/automation/")) return branchCreated ? {object: {sha: pinCommit}} : null;
    if (resource.endsWith(`/git/commits/${input.baseCommit}`)) return {tree: {sha: baseTree}};
    if (method === "POST" && resource.endsWith("/git/trees")) {
      assert.equal(body.base_tree, baseTree);
      assert.equal(body.tree.length, 1);
      assert.equal(body.tree[0].path, "frameworks/agent-harness-install/scripts/lib/openshell.sh");
      assert.equal(body.tree[0].content, candidatePins(input.source, input.version, input.checksum));
      return {sha: pinTree};
    }
    if (method === "POST" && resource.endsWith("/git/commits")) {
      assert.equal(body.tree, pinTree);
      assert.deepEqual(body.parents, [input.baseCommit]);
      commitCreated = true;
      return {sha: pinCommit};
    }
    if (method === "POST" && resource.endsWith("/git/refs")) {
      assert.ok(commitCreated, "pin commit must exist before branch creation");
      assert.equal(body.sha, pinCommit);
      branchCreated = true;
      return {object: {sha: pinCommit}};
    }
    const pull = draftPullFixture(method, resource, body, pinCommit);
    if (pull !== undefined) return pull;
    throw Error(`Unexpected request: ${method} ${resource}`);
  });
  assert.deepEqual(result, {existing: false, url: "https://github.com/example/repo/pull/12"});
});

test("upgrade publisher rejects changed branch or PR heads during publication", async () => {
  const input = upgradeFixture(), expected = "c".repeat(40), other = "d".repeat(40);
  for (const scenario of ["branch-before-pr", "created-pr", "branch-after-pr", "reconciled-pr"]) {
    const calls = [];
    let branchReads = 0, pullQueries = 0;
    await assert.rejects(publishOpenShellUpgrade(input, async (method, resource, body) => {
      calls.push({method, resource, body});
      if (resource.includes("/pulls?")) {
        pullQueries++;
        return pullQueries === 1 ? [] : [{number: 12, html_url: "https://github.com/example/repo/pull/12", draft: true, head: {sha: other}}];
      }
      if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
      if (method === "GET" && resource.includes("/git/ref/heads/automation/")) {
        branchReads++;
        if (branchReads === 1) return null;
        if (scenario === "branch-before-pr" || (scenario === "branch-after-pr" && branchReads > 2))
          return {object: {sha: other}};
        return {object: {sha: expected}};
      }
      const atomic = atomicGitFixture(method, resource, calls, expected);
      if (atomic !== undefined) return atomic;
      if (method === "POST" && resource.endsWith("/pulls")) {
        if (scenario === "reconciled-pr") throw Error("request timed out");
        return {number: 12, html_url: "https://github.com/example/repo/pull/12", draft: true,
          head: {sha: scenario === "created-pr" ? other : expected}};
      }
      throw Error(`Unexpected request: ${method} ${resource}`);
    }), /changed after validation|head differs/, scenario);
    if (scenario === "branch-before-pr")
      assert.equal(calls.some(call => call.method === "POST" && call.resource.endsWith("/pulls")), false);
  }
});

test("upgrade publisher creates an evidence-free draft before verifying a raced PR head", async () => {
  const input = upgradeFixture(), calls = [], pinCommit = "c".repeat(40);
  await assert.rejects(publishOpenShellUpgrade(input, async (method, resource, body) => {
    calls.push({method, resource, body});
    if (resource.includes("/pulls?")) return [];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    const atomic = atomicGitFixture(method, resource, calls, pinCommit);
    if (atomic !== undefined) return atomic;
    if (method === "POST" && resource.endsWith("/pulls"))
      return {number: 12, html_url: "https://github.com/example/repo/pull/12", draft: true, head: {sha: "d".repeat(40)}};
    throw Error(`Unexpected request: ${method} ${resource}`);
  }), /head differs/);
  const creation = calls.find(call => call.method === "POST" && call.resource.endsWith("/pulls"));
  assert.equal(creation.body.draft, true);
  assert.doesNotMatch(creation.body.body, /Passing live acceptance|actions\/runs\/123/);
  assert.equal(calls.some(call => call.method === "PATCH"), false);
});

test("upgrade publisher rejects an existing PR with a mismatched head", async () => {
  const input = upgradeFixture(), pinCommit = "d".repeat(40), calls = [];
  const updated = Buffer.from(candidatePins(input.source, input.version, input.checksum));
  const sha = createHash("sha1").update(`blob ${updated.length}\0`).update(updated).digest("hex");
  await assert.rejects(publishOpenShellUpgrade(input, async (method, resource) => {
    calls.push({method, resource});
    if (resource.includes("/pulls?"))
      return [{html_url: "https://github.com/example/repo/pull/12", head: {sha: "e".repeat(40)}}];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    if (resource.includes("/git/ref/heads/automation/")) return {object: {sha: pinCommit}};
    if (resource.endsWith(`/git/commits/${pinCommit}`)) return {parents: [{sha: input.baseCommit}]};
    if (resource.includes("/compare/")) return {status: "ahead", merge_base_commit: {sha: input.baseCommit},
      total_commits: 1, files: [{filename: "frameworks/agent-harness-install/scripts/lib/openshell.sh", status: "modified", sha}]};
    throw Error(`Unexpected request: ${method} ${resource}`);
  }), /head differs/);
  assert.equal(calls.some(call => call.method !== "GET"), false);
});

test("upgrade publisher reconciles an ambiguous PR creation response", async () => {
  const input = upgradeFixture(), calls = [], pinCommit = "c".repeat(40);
  let queries = 0;
  const result = await publishOpenShellUpgrade(input, async (method, resource, body) => {
    calls.push({method, resource, body});
    if (resource.includes("/pulls?")) return ++queries === 1 ? [] : [{number: 12, html_url: "https://github.com/example/repo/pull/12", draft: true, head: {sha: pinCommit}}];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    const atomic = atomicGitFixture(method, resource, calls, pinCommit);
    if (atomic !== undefined) return atomic;
    if (method === "POST" && resource.endsWith("/pulls")) throw Error("request timed out");
    const pull = draftPullFixture(method, resource, body, pinCommit);
    if (pull !== undefined) return pull;
    throw Error(`Unexpected request: ${method} ${resource}`);
  });
  assert.deepEqual(result, {existing: true, url: "https://github.com/example/repo/pull/12"});
  assert.ok(calls.some(call => call.method === "PATCH" && call.resource.endsWith("/pulls/12")));
});

test("upgrade publisher leaves a timed-out non-draft PR untouched", async () => {
  const input = upgradeFixture(), calls = [], pinCommit = "c".repeat(40);
  let queries = 0;
  await assert.rejects(publishOpenShellUpgrade(input, async (method, resource, body) => {
    calls.push({method, resource, body});
    if (resource.includes("/pulls?")) return ++queries === 1 ? [] :
      [{number: 12, html_url: "https://github.com/example/repo/pull/12", draft: false, head: {sha: pinCommit}}];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    const atomic = atomicGitFixture(method, resource, calls, pinCommit);
    if (atomic !== undefined) return atomic;
    if (method === "POST" && resource.endsWith("/pulls")) throw Error("request timed out");
    throw Error(`Unexpected request: ${method} ${resource}`);
  }), /head differs/);
  assert.equal(calls.some(call => call.method === "PATCH"), false);
  const creation = calls.find(call => call.method === "POST" && call.resource.endsWith("/pulls"));
  assert.equal(creation.body.draft, true);
  assert.doesNotMatch(creation.body.body, /Passing live acceptance|actions\/runs\/123/);
});

test("upgrade publisher fails if a draft head changes during evidence publication", async () => {
  const input = upgradeFixture(), calls = [], pinCommit = "c".repeat(40);
  await assert.rejects(publishOpenShellUpgrade(input, async (method, resource, body) => {
    calls.push({method, resource, body});
    if (resource.includes("/pulls?")) return [];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    const atomic = atomicGitFixture(method, resource, calls, pinCommit);
    if (atomic !== undefined) return atomic;
    if (method === "PATCH" && resource.endsWith("/pulls/12"))
      return {number: 12, html_url: "https://github.com/example/repo/pull/12", draft: true,
        head: {sha: "d".repeat(40)}, body: body.body};
    const pull = draftPullFixture(method, resource, body, pinCommit);
    if (pull !== undefined) return pull;
    throw Error(`Unexpected request: ${method} ${resource}`);
  }), /head differs/);
  const evidence = calls.find(call => call.method === "PATCH" && call.resource.endsWith("/pulls/12"));
  assert.match(evidence.body.body, /Validated pin commit: c{40}/);
  assert.equal(calls.some(call => call.resource.includes("graphql")), false);
});

test("publisher test mode creates a unique draft PR without acceptance claims or retries", async () => {
  const input = {...upgradeFixture(), testMode: true, candidateCommit: "f".repeat(40)};
  const calls = [], pinCommit = "c".repeat(40);
  const result = await publishOpenShellUpgrade(input, async (method, resource, body) => {
    calls.push({method, resource, body});
    if (resource.includes("/pulls?")) return [];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    const atomic = atomicGitFixture(method, resource, calls, pinCommit);
    if (atomic !== undefined) return atomic;
    if (method === "POST" && resource.endsWith("/pulls")) {
      assert.equal(body.title, "[test] OpenShell publication check 123");
      assert.equal(body.head, "example:automation/openshell-test-123");
      assert.equal(body.draft, true);
      assert.match(body.body, /Publisher candidate commit: f{40}/);
      assert.match(body.body, /draft publication test only/);
      assert.match(body.body, /Workflow base commit: a{40}/);
      assert.doesNotMatch(body.body, /Passing live acceptance|Validated AHI commit/);
      return {html_url: "https://github.com/example/repo/pull/12", head: {sha: pinCommit}, draft: true};
    }
    throw Error(`Unexpected request: ${method} ${resource}`);
  });
  assert.deepEqual(result, {existing: false, url: "https://github.com/example/repo/pull/12"});
  assert.equal(calls.some(call => call.method === "POST" && call.resource.endsWith("/dispatches")), false);
  const branch = calls.find(call => call.method === "POST" && call.resource.endsWith("/git/refs"));
  assert.equal(branch.body.ref, "refs/heads/automation/openshell-test-123");
  await assert.rejects(publishOpenShellUpgrade({...input, candidateCommit: "bad"}, async () =>
    assert.fail("Invalid candidate SHA must be rejected before network access")), /Invalid publication test candidate commit/);
});

test("upgrade publisher creates a pin commit and PR with acceptance evidence", async () => {
  const input = upgradeFixture();
  const calls = [];
  const result = await publishOpenShellUpgrade(input, async (method, resource, body) => {
    calls.push({method, resource, body});
    if (resource.includes("/pulls?")) return [];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    const atomic = atomicGitFixture(method, resource, calls);
    if (atomic !== undefined) return atomic;
    const pull = draftPullFixture(method, resource, body);
    if (pull !== undefined) return pull;
    return {};
  });
  assert.equal(result.existing, false);
  const tree = calls.find(call => call.method === "POST" && call.resource.endsWith("/git/trees"));
  assert.equal(tree.body.tree[0].content, candidatePins(input.source, input.version, input.checksum));
  const pr = calls.find(call => call.method === "POST" && call.resource.endsWith("/pulls"));
  assert.equal(pr.body.draft, true);
  assert.doesNotMatch(pr.body.body, /Passing live acceptance|actions\/runs\/123/);
  const evidence = calls.find(call => call.method === "PATCH" && call.resource.endsWith("/pulls/12"));
  assert.match(evidence.body.body, /actions\/runs\/123/);
  assert.match(evidence.body.body, new RegExp(`Upgrade branch base: ${input.baseCommit}`));
  assert.match(evidence.body.body, /not independently authenticated/);
  assert.match(evidence.body.body, /Validated pin commit: c{40}/);
  assert.equal(pr.body.head, "example:automation/openshell-0.1.10");
});

test("upgrade publisher writes an upstream branch separately from PR operations", async () => {
  const input = upgradeFixture(), pinCommit = "d".repeat(40);
  const upstreamCalls = [], branchCalls = [];
  const result = await publishOpenShellUpgrade(input, async (method, resource, body) => {
    upstreamCalls.push({method, resource, body});
    if (resource.includes("/pulls?")) return [];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    const atomic = atomicGitFixture(method, resource, branchCalls, pinCommit);
    if (atomic !== undefined) return atomic;
    const pull = draftPullFixture(method, resource, body, pinCommit);
    if (pull !== undefined) return pull;
    throw Error(`Unexpected upstream request: ${method} ${resource}`);
  }, async (method, resource, body) => {
    branchCalls.push({method, resource, body});
    const atomic = atomicGitFixture(method, resource, branchCalls, pinCommit);
    if (atomic !== undefined) return atomic;
    throw Error(`Unexpected branch request: ${method} ${resource}`);
  });
  assert.deepEqual(result, {existing: false, url: "https://github.com/example/repo/pull/12"});
  assert.deepEqual(branchCalls.find(call => call.resource.endsWith("/git/refs")).body,
    {ref: "refs/heads/automation/openshell-0.1.10", sha: pinCommit});
  assert.deepEqual(branchCalls.find(call => call.resource.endsWith("/git/commits")).body.parents, [input.baseCommit]);
  const pr = upstreamCalls.find(call => call.method === "POST" && call.resource.endsWith("/pulls"));
  assert.equal(pr.body.head, "example:automation/openshell-0.1.10");
  assert.equal(pr.body.base, "main");
});

test("upgrade publisher writes to the configured fork and opens the PR upstream", async () => {
  const input = {...upgradeFixture(), forkRepository: "bot/repo"};
  const upstreamCalls = [], forkCalls = [];
  const pinCommit = "c".repeat(40);
  const result = await publishOpenShellUpgrade(input, async (method, resource, body) => {
    upstreamCalls.push({method, resource, body});
    if (resource.includes("/pulls?")) return [];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    const atomic = atomicGitFixture(method, resource, forkCalls, pinCommit);
    if (atomic !== undefined) return atomic;
    const pull = draftPullFixture(method, resource, body, pinCommit);
    if (pull !== undefined) return pull;
    return {};
  }, async (method, resource, body) => {
    forkCalls.push({method, resource, body});
    if (resource === "/repos/bot/repo")
      return {full_name: "bot/repo", fork: true, owner: {login: "bot"}, parent: {full_name: "example/repo"}};
    const atomic = atomicGitFixture(method, resource, forkCalls, pinCommit);
    if (atomic !== undefined) return atomic;
    return {};
  });
  assert.deepEqual(result, {existing: false, url: "https://github.com/example/repo/pull/12"});
  assert.ok(forkCalls.some(call => call.method === "POST" && call.resource === "/repos/bot/repo/git/refs"));
  assert.ok(forkCalls.some(call => call.method === "POST" && call.resource === "/repos/bot/repo/git/trees"));
  const pr = upstreamCalls.find(call => call.method === "POST" && call.resource.endsWith("/pulls"));
  assert.equal(pr.body.head, "bot:automation/openshell-0.1.10");
  assert.ok(upstreamCalls.some(call => call.method === "POST" && call.resource.endsWith("/pulls")));
  assert.equal(upstreamCalls.some(call => call.resource === "/repos/bot/repo/git/refs"), false);
});

test("upgrade publisher rejects a configured repository that is not an upstream fork", async () => {
  const input = {...upgradeFixture(), forkRepository: "bot/repo"};
  const forkCalls = [];
  await assert.rejects(publishOpenShellUpgrade(input, async (method, resource) => {
    if (resource.includes("/pulls?")) return [];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    return {};
  }, async (method, resource) => {
    forkCalls.push({method, resource});
    return {full_name: "bot/repo", fork: false, owner: {login: "bot"}};
  }), /not a fork of the upstream/);
  assert.equal(forkCalls.some(call => call.method === "POST"), false);
});

test("upgrade publisher tolerates unrelated main advances", async () => {
  const input = upgradeFixture();
  const currentMain = "d".repeat(40), pinCommit = "c".repeat(40);
  const calls = [];
  const result = await publishOpenShellUpgrade(input, async (method, resource, body) => {
    calls.push({method, resource, body});
    if (resource.includes("/pulls?")) return [];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: currentMain}};
    if (resource.includes("/compare/")) return {status: "ahead", merge_base_commit: {sha: input.baseCommit}, files: [{filename: "README.md"}]};
    const atomic = atomicGitFixture(method, resource, calls, pinCommit);
    if (atomic !== undefined) return atomic;
    const pull = draftPullFixture(method, resource, body, pinCommit);
    if (pull !== undefined) return pull;
    return {};
  });
  assert.equal(result.existing, false);
  assert.deepEqual(calls.find(call => call.method === "POST" && call.resource.endsWith("/git/refs")).body,
    {ref: "refs/heads/automation/openshell-0.1.10", sha: pinCommit});
  assert.deepEqual(calls.find(call => call.resource.endsWith("/git/commits")).body.parents, [currentMain]);
  const evidence = calls.find(call => call.method === "PATCH" && call.resource.endsWith("/pulls/12"));
  assert.match(evidence.body.body, new RegExp(`Validated AHI commit: ${input.baseCommit}`));
  assert.match(evidence.body.body, new RegExp(`Upgrade branch base: ${currentMain}`));
});

test("upgrade publisher preserves acceptance if unrelated main changes after branch creation", async () => {
  const input = upgradeFixture(), currentMain = "d".repeat(40), calls = [];
  let mainReads = 0;
  const result = await publishOpenShellUpgrade(input, async (method, resource, body) => {
    calls.push({method, resource, body});
    if (resource.includes("/pulls?")) return [];
    if (resource.endsWith("/git/ref/heads/main"))
      return {object: {sha: ++mainReads === 1 ? input.baseCommit : currentMain}};
    if (resource.includes("/compare/")) return {status: "ahead", merge_base_commit: {sha: input.baseCommit},
      files: [{filename: "README.md"}]};
    const atomic = atomicGitFixture(method, resource, calls);
    if (atomic !== undefined) return atomic;
    const pull = draftPullFixture(method, resource, body);
    if (pull !== undefined) return pull;
    return {};
  });
  assert.equal(result.existing, false);
  assert.equal(calls.find(call => call.method === "POST" && call.resource.endsWith("/git/refs")).body.sha, "c".repeat(40));
  assert.equal(calls.some(call => call.resource.endsWith("/dispatches")), false);
});

test("upgrade publisher stops when the stale-acceptance retry budget is exhausted", async () => {
  const input = upgradeFixture();
  input.retryCount = 2;
  const calls = [];
  await assert.rejects(publishOpenShellUpgrade(input, async (method, resource, body) => {
    calls.push({method, resource, body});
    if (resource.includes("/pulls?")) return [];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: "d".repeat(40)}};
    if (resource.includes("/compare/")) return {status: "ahead", merge_base_commit: {sha: input.baseCommit},
      files: [{filename: "frameworks/agent-harness-install/scripts/lib/agents.sh"}]};
    return null;
  }), /stale after 2 automatic retries/);
  assert.equal(calls.some(call => call.method === "POST" && call.resource.endsWith("/dispatches")), false);
  assert.equal(calls.some(call => call.method === "POST" && call.resource.endsWith("/git/refs")), false);
});

test("upgrade publisher removes its own branch if relevant main files change during publication", async () => {
  const input = {...upgradeFixture(), branchToken: "fixture-branch-token"};
  const currentMain = "d".repeat(40), pinCommit = "c".repeat(40);
  const calls = [];
  const deletions = [];
  let mainReads = 0;
  await assert.rejects(publishOpenShellUpgrade(input, async (method, resource, body) => {
    calls.push({method, resource, body});
    if (resource.includes("/pulls?")) return [];
    if (resource.endsWith("/git/ref/heads/main")) {
      mainReads++;
      return {object: {sha: mainReads === 1 ? input.baseCommit : currentMain}};
    }
    if (resource.includes("/compare/")) return {status: "ahead", merge_base_commit: {sha: input.baseCommit},
      files: [{filename: "frameworks/agent-harness-install/scripts/lib/openshell.sh"}]};
    const atomic = atomicGitFixture(method, resource, calls, pinCommit);
    if (atomic !== undefined) return atomic;
    if (resource.endsWith("/dispatches")) return null;
    return {};
  }, undefined, (repository, branch, sha, token) => deletions.push({repository, branch, sha, token})), /dispatched fresh validation retry 1\/2/);
  assert.deepEqual(deletions, [{repository: input.repository, branch: "automation/openshell-0.1.10",
    sha: pinCommit, token: input.branchToken}]);
  assert.equal(calls.some(call => call.method === "POST" && call.resource.endsWith("/pulls")), false);
});

test("upgrade branch cleanup uses an exact SHA lease without exposing the token in arguments", () => {
  const sha = "c".repeat(40);
  deleteUpgradeBranch("bot/repo", "automation/openshell-0.1.10", sha, "secret", (command, args, options) => {
    assert.equal(command, "git");
    assert.ok(args.includes(`--force-with-lease=refs/heads/automation/openshell-0.1.10:${sha}`));
    assert.ok(args.includes(":refs/heads/automation/openshell-0.1.10"));
    assert.equal(args.join(" ").includes("secret"), false);
    assert.match(options.env.GIT_CONFIG_VALUE_0, /^AUTHORIZATION: basic /);
    return {status: 0};
  });
  assert.throws(() => deleteUpgradeBranch("bot/repo", "automation/openshell-0.1.10", sha, "secret",
    () => ({status: 1})), /manual review required/);
});

test("upgrade branch cleanup refuses to delete a concurrently advanced Git ref", context => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "openshell-git-"));
  context.after(() => {
    const makeWritable = entry => {
      if (fs.statSync(entry).isDirectory())
        for (const child of fs.readdirSync(entry)) makeWritable(path.join(entry, child));
      fs.chmodSync(entry, 0o700);
    };
    makeWritable(directory);
    fs.rmSync(directory, {recursive: true, force: true, maxRetries: 10, retryDelay: 100});
  });
  const remote = path.join(directory, "remote.git"), local = path.join(directory, "local");
  fs.mkdirSync(local);
  const git = (...args) => {
    const result = spawnSync("git", args, {cwd: local, encoding: "utf8"});
    assert.equal(result.status, 0, result.stderr);
    return result.stdout.trim();
  };
  git("init", "--bare", remote);
  git("init");
  git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-m", "initial");
  const initial = git("rev-parse", "HEAD");
  git("push", remote, "HEAD:refs/heads/automation/openshell-0.1.10");
  git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-m", "advanced");
  const advanced = git("rev-parse", "HEAD");
  git("push", remote, "HEAD:refs/heads/automation/openshell-0.1.10");
  const execute = (command, args, options) => spawnSync(command,
    args.map(arg => arg === "https://github.com/bot/repo.git" ? remote : arg), {...options, cwd: local});
  assert.throws(() => deleteUpgradeBranch("bot/repo", "automation/openshell-0.1.10", initial, "token", execute), /manual review required/);
  assert.match(git("--git-dir", remote, "rev-parse", "refs/heads/automation/openshell-0.1.10"), new RegExp(`^${advanced}$`));
  deleteUpgradeBranch("bot/repo", "automation/openshell-0.1.10", advanced, "token", execute);
  assert.equal(git("--git-dir", remote, "for-each-ref", "--format=%(refname)", "refs/heads/automation/openshell-0.1.10"), "");
});

test("upgrade publisher does not create a branch when pin tree creation fails", async () => {
  const input = upgradeFixture(), deletions = [], calls = [];
  await assert.rejects(publishOpenShellUpgrade(input, async (method, resource) => {
    calls.push({method, resource});
    if (resource.includes("/pulls?")) return [];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    if (resource.includes("/git/ref/heads/automation/")) return null;
    if (resource.endsWith(`/git/commits/${input.baseCommit}`)) return {tree: {sha: "e".repeat(40)}};
    if (resource.endsWith("/git/trees")) throw Error("pin write failed");
    return {};
  }, undefined, (repository, branch, sha) => deletions.push({repository, branch, sha})), /pin write failed/);
  assert.deepEqual(deletions, []);
  assert.equal(calls.some(call => call.resource.endsWith("/git/refs")), false);
});

test("candidate pins replace only the exact version and checksum assignments", () => {
  const source = 'HARNESS_OPENSHELL_VERSION="0.1.5"\r\nHARNESS_OPENSHELL_INSTALL_SHA256="old"\r\nother=value\r\n';
  assert.equal(candidatePins(source, "0.2.0-rc.1", "a".repeat(64)),
    `HARNESS_OPENSHELL_VERSION="0.2.0-rc.1"\r\nHARNESS_OPENSHELL_INSTALL_SHA256="${"a".repeat(64)}"\r\nother=value\r\n`);
});

test("candidate pins reject unsafe inputs and missing or duplicate assignments", () => {
  const source = 'HARNESS_OPENSHELL_VERSION="0.1.5"\nHARNESS_OPENSHELL_INSTALL_SHA256="old"\n';
  for (const version of ["", "v0.2.0", "0.2.0\nINJECTED=1", "../0.2.0", "01.2.3", "0.2.0+build"])
    assert.throws(() => candidatePins(source, version, "a".repeat(64)), /Invalid candidate/);
  for (const checksum of ["", "a".repeat(63), "A".repeat(64), "g".repeat(64)])
    assert.throws(() => candidatePins(source, "0.2.0", checksum), /SHA-256/);
  assert.throws(() => candidatePins("", "0.2.0", "a".repeat(64)), /exactly one/);
  assert.throws(() => candidatePins(source + source, "0.2.0", "a".repeat(64)), /exactly one/);
});

test("candidate CLI updates only valid disposable pin files", context => {
  const {directory} = fixture(context);
  const file = path.join(directory, "pins.sh");
  const source = 'HARNESS_OPENSHELL_VERSION="0.1.5"\nHARNESS_OPENSHELL_INSTALL_SHA256="old"\n';
  fs.writeFileSync(file, source);
  const cli = fileURLToPath(new URL("./hosted-openshell-report.mjs", import.meta.url));
  const invalid = spawnSync(process.execPath, [cli, "candidate", "0.2.0", "bad", file]);
  assert.notEqual(invalid.status, 0);
  assert.equal(fs.readFileSync(file, "utf8"), source);
  const valid = spawnSync(process.execPath, [cli, "candidate", "0.2.0", "b".repeat(64), file]);
  assert.equal(valid.status, 0);
  assert.equal(fs.readFileSync(file, "utf8"), candidatePins(source, "0.2.0", "b".repeat(64)));
});

function fixture(context) {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "hosted-openshell-"));
  context.after(() => fs.rmSync(directory, {recursive: true, force: true}));
  const write = (name, data) => fs.writeFileSync(path.join(directory, name), JSON.stringify(data));
  write("metadata.json", {repositoryVisibility: "public", runnerEnvironment: "github-hosted"});
  for (const stage of stages) write(`${stage}.json`, {stage, code: 0, signal: null, seconds: 60});
  fs.writeFileSync(path.join(directory, "integration.tap"), "TAP version 13\nok 1 - acceptance\n1..1\n");
  return {directory, write, outcomes: Object.fromEntries(stages.map(stage => [stage, "success"]))};
}

test("usage summary links to current GitHub billing policy without asserting a price", context => {
  const {directory, outcomes} = fixture(context);
  const result = buildSummary(directory, outcomes);
  assert.equal(result.success, true);
  assert.match(result.markdown, /https:\/\/docs\.github\.com\/en\/billing\/concepts\/product-billing\/github-actions/);
  assert.doesNotMatch(result.markdown, /\$0|4-core|8-core|monthly projections/);
});

test("candidate evidence requires the requested version and installer checksum", context => {
  const {directory, outcomes, write} = fixture(context);
  const metadata = {candidateVersion: "0.2.0-rc.1", candidateInstallerSha256: "a".repeat(64), openshellVersion: "openshell 0.2.0-rc.1"};
  write("metadata.json", metadata);
  const result = buildSummary(directory, outcomes);
  assert.equal(result.success, true);
  assert.match(result.markdown, /Requested candidate: 0\.2\.0-rc\.1; installer SHA-256:/);
  write("metadata.json", {...metadata, openshellVersion: "openshell 0.1.5"});
  assert.equal(buildSummary(directory, outcomes).success, false);
  write("metadata.json", {...metadata, candidateInstallerSha256: ""});
  assert.equal(buildSummary(directory, outcomes).success, false);
});

for (const stage of stages) {
  test(`missing or failed ${stage} cannot pass`, context => {
    const {directory, outcomes, write} = fixture(context);
    fs.unlinkSync(path.join(directory, `${stage}.json`));
    assert.equal(buildSummary(directory, outcomes).success, false);
    write(`${stage}.json`, {stage, code: 1, signal: null, seconds: 1});
    assert.equal(buildSummary(directory, outcomes).success, false);
    write(`${stage}.json`, {stage, code: 0, signal: null, seconds: 1});
    outcomes[stage] = "skipped";
    assert.equal(buildSummary(directory, outcomes).success, false);
  });
}

for (const tap of ["", "ok 1 - truncated\n", "not ok 1 - failure\n1..1\n", "ok 1 - optional # SKIP\n1..1\n"]) {
  test(`invalid acceptance fails closed: ${JSON.stringify(tap)}`, context => {
    const {directory, outcomes} = fixture(context);
    fs.writeFileSync(path.join(directory, "integration.tap"), tap);
    assert.equal(buildSummary(directory, outcomes).success, false);
  });
}

test("pull request summaries distinguish tested merge and head commits", context => {
  const {directory, outcomes, write} = fixture(context);
  write("metadata.json", {eventName: "pull_request", commit: "merge-sha", headCommit: "head-sha"});
  const markdown = buildSummary(directory, outcomes).markdown;
  assert.match(markdown, /Tested merge commit: merge-sha/);
  assert.match(markdown, /PR head commit: head-sha/);
  write("metadata.json", {eventName: "schedule", commit: "main-sha"});
  const scheduled = buildSummary(directory, outcomes).markdown;
  assert.match(scheduled, /Tested commit: main-sha/);
  assert.doesNotMatch(scheduled, /merge commit|PR head commit/);
});

test("metadata records event and both PR commit identities", context => {
  const {directory} = fixture(context);
  const script = fileURLToPath(new URL("./hosted-openshell-report.mjs", import.meta.url));
  const result = spawnSync(process.execPath, [script, "metadata", directory], {
    env: {...process.env, PATH: directory, GITHUB_EVENT_NAME: "pull_request",
      GITHUB_SHA: "merge-sha", HOSTED_PR_HEAD_SHA: "head-sha"}, encoding: "utf8"
  });
  assert.equal(result.status, 0, result.stderr);
  const metadata = JSON.parse(fs.readFileSync(path.join(directory, "metadata.json"), "utf8"));
  assert.equal(metadata.eventName, "pull_request");
  assert.equal(metadata.commit, "merge-sha");
  assert.equal(metadata.headCommit, "head-sha");
});

test("mismatched stage identity is rejected", context => {
  const {directory, outcomes, write} = fixture(context);
  write("prepare.json", {stage: "integration", code: 0, signal: null, seconds: 1});
  assert.throws(() => buildSummary(directory, outcomes), /Stage receipt mismatch/);
});

test("missing resource measurements are not reported as zero", context => {
  const {directory, outcomes} = fixture(context);
  assert.match(buildSummary(directory, outcomes).markdown, /RAM: unavailable/);
});

test("stage wrapper propagates command failure and records resources", async context => {
  const {directory} = fixture(context);
  assert.equal(await runStage("prepare", directory, process.execPath, ["-e", "process.exit(7)"]), 7);
  const record = JSON.parse(fs.readFileSync(path.join(directory, "prepare.json"), "utf8"));
  assert.equal(record.code, 7);
  assert.ok(record.seconds >= 0);
  assert.ok(record.usedDiskBytes > 0);
});

test("stage wrapper records launch failures", async context => {
  const {directory} = fixture(context);
  assert.notEqual(await runStage("prepare", directory, path.join(directory, "missing-command"), []), 0);
  assert.match(JSON.parse(fs.readFileSync(path.join(directory, "prepare.json"), "utf8")).spawnError, /ENOENT/);
});

function cleanupFixture(context) {
  const {directory: home} = fixture(context);
  const stateDirectory = ".agent-harness-ci-0123456789abcdef";
  const root = path.join(home, stateDirectory);
  const agents = ["openclaw", "deepagents-code", "hermes"];
  for (const agent of agents) {
    const directory = path.join(root, "openshell", agent);
    fs.mkdirSync(directory, {recursive: true});
    fs.writeFileSync(path.join(directory, "profile.json"), "{}");
  }
  return {home, stateDirectory, root, agents};
}

test("cleanup retries all acceptance profiles with the recorded root, not the default deployment", context => {
  const {home, stateDirectory, root, agents} = cleanupFixture(context);
  const deployment = path.join(home, ".agent-harness-install");
  fs.mkdirSync(deployment);
  fs.writeFileSync(path.join(deployment, "sentinel"), "preserve");
  const calls = [];
  const result = retryAcceptanceCleanup(stateDirectory, {home, uninstaller: "fixture-uninstall", execute(command, args, options) {
    assert.equal(command, "timeout");
    const agent = args[args.indexOf("--harness") + 1];
    assert.deepEqual(args, ["180", "bash", "fixture-uninstall", "--runtime", "openshell", "--sandbox-only", "--harness", agent, "--yes"]);
    assert.equal(options.env.HARNESS_STATE_DIRNAME, stateDirectory);
    assert.equal(options.env.HOME, home);
    calls.push(agent);
    const directory = path.join(root, "openshell", agent);
    fs.renameSync(path.join(directory, "profile.json"), path.join(directory, "removed-profile.json"));
    return {status: 0};
  }});
  assert.equal(result, 0);
  assert.deepEqual(calls, agents);
  assert.equal(fs.readFileSync(path.join(deployment, "sentinel"), "utf8"), "preserve");
});

test("cleanup failure remains failed while other acceptance profiles are attempted", context => {
  const {home, stateDirectory, agents} = cleanupFixture(context);
  const calls = [];
  const result = retryAcceptanceCleanup(stateDirectory, {home, execute(command, args) {
    const agent = args[args.indexOf("--harness") + 1];
    calls.push(agent);
    return {status: agent === "openclaw" ? 1 : 0};
  }});
  assert.equal(result, 1);
  assert.deepEqual(calls, agents);
});

test("cleanup skips absent and already archived acceptance profiles", context => {
  const {home, stateDirectory, root, agents} = cleanupFixture(context);
  for (const agent of agents) fs.unlinkSync(path.join(root, "openshell", agent, "profile.json"));
  const execute = () => assert.fail("No active acceptance profile should be uninstalled");
  assert.equal(retryAcceptanceCleanup(stateDirectory, {home, execute}), 0);
  fs.rmSync(root, {recursive: true});
  assert.equal(retryAcceptanceCleanup(stateDirectory, {home, execute}), 0);
});

test("cleanup rejects invalid roots before invoking uninstall", context => {
  const {home} = cleanupFixture(context);
  for (const stateDirectory of ["", "../outside", ".agent-harness-install", ".agent-harness-ci-not-a-token"])
    assert.throws(() => retryAcceptanceCleanup(stateDirectory, {home, execute: () => assert.fail("Unsafe uninstall")}), /Invalid acceptance ownership root/);
});

test("cleanup rejects a symlinked ownership root before invoking uninstall", context => {
  const {home, stateDirectory, root} = cleanupFixture(context);
  const target = path.join(home, "foreign-root");
  fs.renameSync(root, target);
  fs.symlinkSync(target, root, "junction");
  assert.throws(() => retryAcceptanceCleanup(stateDirectory, {home, execute: () => assert.fail("Unsafe uninstall")}), /Unsafe acceptance ownership path/);
});

for (const scenario of [
  {name: "successful cleanup", cleanup: 0, uninstall: 0, containers: "", expected: 0},
  {name: "acceptance cleanup fails", cleanup: 1, uninstall: 0, containers: "", expected: 1},
  {name: "full uninstall fails", cleanup: 0, uninstall: 1, containers: "", expected: 1},
  {name: "managed container remains", cleanup: 0, uninstall: 0, containers: "agent-harness-install-ir", expected: 1}
]) {
  test(`hosted uninstall: ${scenario.name}`, {skip: process.platform !== "linux"}, context => {
    const {directory} = fixture(context);
    const bin = path.join(directory, "bin");
    fs.mkdirSync(bin);
    const calls = path.join(directory, "calls");
    const stub = (name, body) => fs.writeFileSync(path.join(bin, name), `#!/bin/bash\n${body}\n`, {mode: 0o755});
    stub("node", `printf "cleanup\\n" >> "$CALLS"; exit ${scenario.cleanup}`);
    stub("timeout", `printf "uninstall\\n" >> "$CALLS"; exit ${scenario.uninstall}`);
    stub("docker", `printf "inspect\\n" >> "$CALLS"; printf "%s\\n" "${scenario.containers}"`);
    fs.symlinkSync("/bin/grep", path.join(bin, "grep"));
    const script = fileURLToPath(new URL("./hosted-openshell-uninstall.sh", import.meta.url));
    const result = spawnSync("/bin/bash", [script], {cwd: directory, encoding: "utf8", env: {
      ...process.env, PATH: bin, HOME: directory, CALLS: calls,
      HARNESS_ACCEPTANCE_STATE_DIRNAME: ".agent-harness-ci-0123456789abcdef"
    }});
    assert.equal(result.status, scenario.expected, result.stderr);
    assert.equal(fs.readFileSync(calls, "utf8"), "cleanup\nuninstall\ninspect\n");
  });
}

test("dcode diagnostics select newest regular logs and bound their output", {skip: process.platform !== "linux"}, context => {
  const {directory} = fixture(context);
  const source = fs.readFileSync(fileURLToPath(new URL("./openshell-integration-test.sh", import.meta.url)), "utf8");
  const match = /exec_in "\$agent" \/usr\/local\/bin\/node -e '([\s\S]*?)' \/tmp \|\| true/.exec(source);
  assert.ok(match, "Missing dcode diagnostic script");
  for (let i = 1; i <= 4; i++) {
    const file = path.join(directory, `deepagents_server_log_${i}.txt`);
    fs.writeFileSync(file, `log-${i}\n${"x".repeat(9000)}END-${i}`);
    fs.utimesSync(file, i, i);
  }
  fs.symlinkSync(path.join(directory, "deepagents_server_log_4.txt"),
    path.join(directory, "deepagents_server_log_link.txt"));
  const result = spawnSync(process.execPath, ["-e", match[1], directory], {encoding: "utf8"});
  assert.equal(result.status, 0, result.stderr);
  assert.doesNotMatch(result.stdout, /log-1|END-|log_link/);
  for (const i of [2, 3, 4]) assert.match(result.stdout, new RegExp(`log-${i}`));
  assert.ok(result.stdout.indexOf("log-4") < result.stdout.indexOf("log-3"));
  assert.ok(result.stdout.indexOf("log-3") < result.stdout.indexOf("log-2"));
  assert.ok(Buffer.byteLength(result.stdout) < 3 * 8192 + 300);
});

test("discovery output works both inside and outside GitHub Actions", context => {
  const {directory} = fixture(context);
  const output = path.join(directory, "github-output");
  writeDiscoveryOutput({available: true, version: "0.1.10", checksum: "abc"}, output);
  assert.equal(fs.readFileSync(output, "utf8"), "available=true\nversion=0.1.10\nchecksum=abc\n");
  const logged = [];
  const originalLog = console.log;
  console.log = value => logged.push(value);
  try { writeDiscoveryOutput({available: false, version: "0.1.5"}, ""); }
  finally { console.log = originalLog; }
  assert.deepEqual(logged, ['{"available":false,"version":"0.1.5"}']);
});