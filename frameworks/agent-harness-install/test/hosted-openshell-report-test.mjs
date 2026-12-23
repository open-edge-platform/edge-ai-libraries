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
import {buildSummary, candidatePins, collectInferenceDiagnostics, deleteUpgradeBranch, discoverOpenShellRelease, githubHeaders, githubRequest, publishOpenShellUpgrade, resolveValidatedMain, retryAcceptanceCleanup, runStage, stages, writeDiscoveryOutput} from "./hosted-openshell-report.mjs";

test("GitHub public-read headers omit Authorization without a token", () => {
  assert.equal(Object.hasOwn(githubHeaders(undefined), "Authorization"), false);
  assert.equal(githubHeaders("test-token").Authorization, "Bearer test-token");
});

test("upgrade workflow separates upstream and fork credentials", () => {
  const workflow = fs.readFileSync(new URL("../../../.github/workflows/agent-harness-openshell-upgrade.yml", import.meta.url), "utf8");
  const match = /^  upgrade:\r?$/m.exec(workflow);
  assert.ok(match);
  const publisher = workflow.slice(match.index);
  assert.match(publisher, /github\.event_name != 'pull_request'/);
  assert.match(publisher, /permissions:\s*\n\s*contents: read\s*\n\s*pull-requests: write\s*\n\s*actions: write/);
  assert.match(publisher, /UPSTREAM_GH_TOKEN: \$\{\{ github\.token \}\}/);
  assert.match(publisher, /FORK_GH_TOKEN: \$\{\{ secrets\.OPENSHELL_UPGRADE_FORK_TOKEN \}\}/);
  assert.match(publisher, /OPENSHELL_UPGRADE_FORK_REPO: \$\{\{ vars\.OPENSHELL_UPGRADE_FORK_REPO \|\| 'edge-ai-libraries' \}\}/);
  assert.doesNotMatch(publisher, /create-github-app-token|OPENSHELL_UPGRADE_APP_/);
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
  const input = upgradeFixture();
  let calls = 0;
  const result = await publishOpenShellUpgrade(input, async () => {
    calls++;
    return [{html_url: "https://github.com/example/repo/pull/12"}];
  });
  assert.deepEqual(result, {existing: true, url: "https://github.com/example/repo/pull/12"});
  assert.equal(calls, 1);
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
    if (resource.endsWith("/pulls")) return {html_url: "https://github.com/example/repo/pull/12"};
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

test("upgrade publisher reconciles an ambiguous PR creation response", async () => {
  const input = upgradeFixture();
  let queries = 0;
  const result = await publishOpenShellUpgrade(input, async (method, resource) => {
    if (resource.includes("/pulls?")) return ++queries === 1 ? [] : [{html_url: "https://github.com/example/repo/pull/12"}];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    if (resource.includes("/git/ref/heads/automation/")) return null;
    if (method === "PUT") return {commit: {sha: "c".repeat(40)}};
    if (method === "POST" && resource.endsWith("/pulls")) throw Error("request timed out");
    return {};
  });
  assert.deepEqual(result, {existing: true, url: "https://github.com/example/repo/pull/12"});
});

test("upgrade publisher creates a pin commit and PR with acceptance evidence", async () => {
  const input = upgradeFixture();
  const calls = [];
  const result = await publishOpenShellUpgrade(input, async (method, resource, body) => {
    calls.push({method, resource, body});
    if (resource.includes("/pulls?")) return [];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    if (resource.includes("/git/ref/heads/automation/")) return null;
    if (method === "PUT") return {commit: {sha: "c".repeat(40)}};
    if (resource.endsWith("/pulls")) return {html_url: "https://github.com/example/repo/pull/1"};
    return {};
  });
  assert.equal(result.existing, false);
  const commit = calls.find(call => call.method === "PUT");
  assert.equal(Buffer.from(commit.body.content, "base64").toString(), candidatePins(input.source, input.version, input.checksum));
  const pr = calls.find(call => call.method === "POST" && call.resource.endsWith("/pulls"));
  assert.match(pr.body.body, /actions\/runs\/123/);
  assert.match(pr.body.body, /sandbox-control validation/);
  assert.match(pr.body.body, /require separate non-GitHub live qualification/);
  assert.match(pr.body.body, new RegExp(`Upgrade branch base: ${input.baseCommit}`));
  assert.match(pr.body.body, /not independently authenticated/);
  assert.equal(pr.body.head, "example:automation/openshell-0.1.10");
});

test("upgrade publisher writes to the configured fork and opens the PR upstream", async () => {
  const input = {...upgradeFixture(), forkRepository: "bot/repo"};
  const upstreamCalls = [], forkCalls = [];
  const pinCommit = "c".repeat(40);
  const result = await publishOpenShellUpgrade(input, async (method, resource, body) => {
    upstreamCalls.push({method, resource, body});
    if (resource.includes("/pulls?")) return [];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    if (resource.endsWith("/pulls")) return {html_url: "https://github.com/example/repo/pull/12"};
    return {};
  }, async (method, resource, body) => {
    forkCalls.push({method, resource, body});
    if (resource === "/repos/bot/repo")
      return {full_name: "bot/repo", fork: true, owner: {login: "bot"}, parent: {full_name: "example/repo"}};
    if (resource.endsWith("/git/ref/heads/automation/openshell-0.1.10")) return null;
    if (method === "PUT") return {commit: {sha: pinCommit}};
    return {};
  });
  assert.deepEqual(result, {existing: false, url: "https://github.com/example/repo/pull/12"});
  assert.ok(forkCalls.some(call => call.method === "POST" && call.resource === "/repos/bot/repo/git/refs"));
  assert.ok(forkCalls.some(call => call.method === "PUT" && call.resource.startsWith("/repos/bot/repo/contents/")));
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
    if (resource.includes("/git/ref/heads/automation/")) return null;
    if (method === "PUT") return {commit: {sha: pinCommit}};
    if (resource.endsWith("/pulls")) return {html_url: "https://github.com/example/repo/pull/1"};
    return {};
  });
  assert.equal(result.existing, false);
  assert.deepEqual(calls.find(call => call.method === "POST" && call.resource.endsWith("/git/refs")).body,
    {ref: "refs/heads/automation/openshell-0.1.10", sha: currentMain});
  const pr = calls.find(call => call.method === "POST" && call.resource.endsWith("/pulls"));
  assert.match(pr.body.body, new RegExp(`Validated AHI commit: ${input.baseCommit}`));
  assert.match(pr.body.body, new RegExp(`Upgrade branch base: ${currentMain}`));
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
    if (resource.includes("/git/ref/heads/automation/")) return null;
    if (method === "PUT") return {commit: {sha: "c".repeat(40)}};
    if (resource.endsWith("/pulls")) return {html_url: "https://github.com/example/repo/pull/1"};
    return {};
  });
  assert.equal(result.existing, false);
  assert.equal(calls.find(call => call.method === "POST" && call.resource.endsWith("/git/refs")).body.sha, input.baseCommit);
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
  const input = upgradeFixture();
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
    if (resource.includes("/git/ref/heads/automation/"))
      return method === "GET" ? (calls.some(call => call.method === "PUT") ? {object: {sha: pinCommit}} : null) : {};
    if (resource.includes("/compare/")) return {status: "ahead", merge_base_commit: {sha: input.baseCommit},
      files: [{filename: "frameworks/agent-harness-install/scripts/lib/openshell.sh"}]};
    if (method === "PUT") return {commit: {sha: pinCommit}};
    if (resource.endsWith("/dispatches")) return null;
    return {};
  }, undefined, (repository, branch, sha) => deletions.push({repository, branch, sha})), /dispatched fresh validation retry 1\/2/);
  assert.deepEqual(deletions, [{repository: input.repository, branch: "automation/openshell-0.1.10", sha: pinCommit}]);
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

test("upgrade publisher cleans up an unchanged branch when the pin write fails", async () => {
  const input = upgradeFixture(), deletions = [];
  await assert.rejects(publishOpenShellUpgrade(input, async (method, resource) => {
    if (resource.includes("/pulls?")) return [];
    if (resource.endsWith("/git/ref/heads/main")) return {object: {sha: input.baseCommit}};
    if (resource.includes("/git/ref/heads/automation/")) return null;
    if (method === "PUT") throw Error("pin write failed");
    return {};
  }, undefined, (repository, branch, sha) => deletions.push({repository, branch, sha})), /pin write failed/);
  assert.deepEqual(deletions, [{repository: input.repository, branch: "automation/openshell-0.1.10", sha: input.baseCommit}]);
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

test("inference diagnostics retain bounded categories without logs or secrets", context => {
  const {directory}=fixture(context), calls=[];
  const execute=(command,args,options)=>{
    calls.push({command,args,options});
    if(args[0]==="inspect") return {status:0,stdout:JSON.stringify({Running:true,OOMKilled:false,ExitCode:0,Secret:"NEVER_EXPORT"})};
    if(args[0]==="stats") return {status:0,stdout:JSON.stringify({CPUPerc:"12.3%",MemPerc:"4.5%",PIDs:"7"})};
    return {status:0,stdout:"2026-12-11T00:00:00Z error timeout NEVER_EXPORT\n2026-12-11T00:00:01Z HTTP 503 rate limit\n2026-12-11T00:00:02Z status_code=429 NEVER_EXPORT\n"};
  };
  collectInferenceDiagnostics(directory,"baseline",{execute,environment:{}});
  const text=fs.readFileSync(path.join(directory,"inference-baseline.json"),"utf8"),data=JSON.parse(text);
  assert.doesNotMatch(text,/NEVER_EXPORT|HTTP 503/);
  assert.equal(data.services.router.logs.counts.timeout,1);
  assert.equal(data.services.router.logs.counts.rateLimit,2);
  assert.equal(data.services.router.logs.counts.http429,1);
  assert.equal(data.services.router.logs.counts.serverError,1);
  assert.equal(data.services.router.logs.lastSeen.timeout,"2026-12-11T00:00:00Z");
  assert.equal(data.services.modelServer.stats.cpuPercent,12.3);
  assert.equal(data.services.modelServer.stats.pids,7);
  assert.equal(calls.length,6);
  assert.ok(calls.every(call=>call.command==="docker" && ["inspect","stats","logs"].includes(call.args[0])));
  assert.ok(calls.every(call=>call.options.timeout===15000 && call.options.maxBuffer===2*1024*1024));
  assert.throws(()=>collectInferenceDiagnostics(directory,"../unsafe",{execute,environment:{}}),/Invalid inference diagnostics label/);
});

test("inference diagnostics record unavailable Docker data without leaking errors", context => {
  const {directory}=fixture(context);
  collectInferenceDiagnostics(directory,"failed",{execute:()=>({status:1,stderr:"SECRET_EXCEPTION"}),environment:{}});
  const text=fs.readFileSync(path.join(directory,"inference-failed.json"),"utf8"),data=JSON.parse(text);
  assert.doesNotMatch(text,/SECRET_EXCEPTION/);
  assert.deepEqual(data.services.router,{state:null,stats:null,logs:null});
  assert.deepEqual(data.services.modelServer,{state:null,stats:null,logs:null});
});

test("hosted workflow captures inference diagnostics before cleanup", () => {
  const workflow=fs.readFileSync(fileURLToPath(new URL("../../../.github/workflows/agent-harness-openshell-hosted.yml",import.meta.url)),"utf8");
  const baseline=workflow.indexOf("name: Capture inference baseline"),integration=workflow.indexOf("name: Run existing live acceptance suite"),
    after=workflow.indexOf("name: Capture inference diagnostics before cleanup"),uninstall=workflow.indexOf("name: Uninstall owned runtime and verify removal");
  assert.ok(baseline>=0 && baseline<integration && integration<after && after<uninstall);
  assert.match(workflow.slice(after,uninstall),/always\(\).*steps\.prepare\.outcome == 'success'/);
});

test("hosted summary makes the narrower security scope explicit", context => {
  const {directory,outcomes}=fixture(context);
  const result=buildSummary(directory,outcomes);
  assert.equal(result.success,true);
  assert.match(result.markdown,/passed for hosted sandbox-control scope/);
  assert.match(result.markdown,/agent-launched tool behavior and resource-limit enforcement are not verified/);
});

test("hosted security selection preserves full agent checks outside GitHub", {skip: process.platform !== "linux"}, () => {
  const source=fs.readFileSync(fileURLToPath(new URL("./openshell-integration-test.sh",import.meta.url)),"utf8");
  const selection=source.match(/if \[\[ "\$\{GITHUB_ACTIONS:-\}" == true \]\]; then\n  security_gate 'LIVE-35[\s\S]*?^fi$/m)?.[0];
  const identity=source.match(/if \[\[ "\$\{GITHUB_ACTIONS:-\}" == true \]\]; then\n  security_gate 'LIVE-39[\s\S]*?^fi$/m)?.[0];
  assert.ok(selection && identity,"Missing hosted security selection");
  const shell=`set -euo pipefail\nsecurity_gate() { printf '%s|%s|%s\\n' "$1" "$2" "${"${3:-}"}"; }\n${selection}\n${identity}`;
  const run=value=>spawnSync("bash",["-c",shell],{encoding:"utf8",env:{...process.env,GITHUB_ACTIONS:value}});
  const hosted=run("true"),local=run("false");
  assert.equal(hosted.status,0,hosted.stderr); assert.equal(local.status,0,local.stderr);
  assert.match(hosted.stdout,/LIVE-35 sandbox egress policy \(agent tool unverified\)\|egress_dynamic_policy\|0/);
  assert.match(hosted.stdout,/LIVE-39 sandbox identities and privileges \(agent tool unverified\)/);
  assert.match(hosted.stdout,/LIVE-40 sandbox resource limits \(agent tool unverified\)/);
  assert.match(local.stdout,/LIVE-35 OpenClaw agent tool follows sandbox egress policy\|egress_dynamic_policy\|1/);
  assert.match(local.stdout,/LIVE-39 OpenClaw and OpenShell identities and privileges/);
  assert.match(local.stdout,/LIVE-40 OpenClaw resource limits bound tasks and open files/);
});

test("hosted process limit check rejects missing gateways and incorrect limits", {skip: process.platform !== "linux"}, context => {
  const {directory}=fixture(context);
  const source=fs.readFileSync(fileURLToPath(new URL("./openshell-integration-test.sh",import.meta.url)),"utf8");
  const check=source.match(/^verify_openclaw_process_limits\(\) \{[\s\S]*?^\}/m)?.[0];
  assert.ok(check,"Missing hosted process limit check");
  fs.mkdirSync(path.join(directory,"42"));
  const limits=path.join(directory,"42","limits");
  const run=command=>spawnSync("bash",["-c",`${check}\nverify_openclaw_process_limits "$1"`,"limit-test",directory],{encoding:"utf8",input:`PID COMMAND\n42 ${command}\n`});
  fs.writeFileSync(limits,"Max open files            1024                 1024                 files\n");
  assert.equal(run("openclaw-gatewa").status,0);
  assert.notEqual(run("other").status,0);
  fs.writeFileSync(limits,"Max open files            1024                 2048                 files\n");
  assert.notEqual(run("openclaw-gatewa").status,0);
});

test("agent identity check is mandatory outside GitHub", {skip: process.platform !== "linux"}, () => {
  const source=fs.readFileSync(fileURLToPath(new URL("./openshell-integration-test.sh",import.meta.url)),"utf8");
  const check=source.match(/if \[\[ "\$\{GITHUB_ACTIONS:-\}" != true \]\]; then\n    openclaw_uid_tool\n  fi/)?.[0];
  assert.ok(check,"Missing hosted identity boundary");
  const shell=`set -euo pipefail\nopenclaw_uid_tool() { exit 7; }\n${check}`;
  const run=value=>spawnSync("bash",["-c",shell],{encoding:"utf8",env:{...process.env,GITHUB_ACTIONS:value}});
  assert.equal(run("true").status,0);
  assert.equal(run("false").status,7);
});

test("hosted resource control fails when process-limit verification fails", {skip: process.platform !== "linux"}, () => {
  const source=fs.readFileSync(fileURLToPath(new URL("./openshell-integration-test.sh",import.meta.url)),"utf8");
  const check=source.match(/if \[\[ "\$\{GITHUB_ACTIONS:-\}" == true \]\]; then\n    docker top "\$container" -eo pid,comm \| verify_openclaw_process_limits \/proc[\s\S]*?^  fi/m)?.[0];
  assert.ok(check,"Missing hosted resource boundary");
  const shell=`set -euo pipefail\ncontainer=fixture VERIFY_RESULT="$1"\ndocker() { printf 'fixture\\n'; }\nverify_openclaw_process_limits() { return "$VERIFY_RESULT"; }\nrun() { ${check}\nexit 99; }\nrun`;
  const run=code=>spawnSync("bash",["-c",shell,"resource-test",String(code)],{encoding:"utf8",env:{...process.env,GITHUB_ACTIONS:"true"}});
  assert.equal(run(0).status,0);
  assert.notEqual(run(1).status,0);
  const nonHosted=spawnSync("bash",["-c",shell,"resource-test","0"],{encoding:"utf8",env:{...process.env,GITHUB_ACTIONS:"false"}});
  assert.equal(nonHosted.status,99);
});

test("focused hosted diagnostics remain separate from full acceptance", () => {
  const workflow=fs.readFileSync(fileURLToPath(new URL("../../../.github/workflows/agent-harness-openshell-focused.yml",import.meta.url)),"utf8");
  assert.match(workflow,/not full acceptance/);
  assert.match(workflow,/for number in 35 39 40/);
  assert.match(workflow,/HARNESS_TEST_FILTER="\$filter"/);
  assert.match(workflow,/--require-no-skips/);
  assert.match(workflow,/inference-diagnostics "\$HOSTED_REPORT_DIR" "before-live\$number"/);
  assert.match(workflow,/inference-diagnostics "\$HOSTED_REPORT_DIR" "after-live\$number"/);
  assert.match(workflow,/cleanup "\$state" \|\| result=1/);
  assert.match(workflow,/exit "\$result"/);
});

test("agent timeout remains a failure when inference diagnostics run", {skip: process.platform !== "linux"}, context => {
  const {directory}=fixture(context);
  const source=fs.readFileSync(fileURLToPath(new URL("./openshell-integration-test.sh",import.meta.url)),"utf8");
  const match=/^egress_agent_attempt\(\) \{[\s\S]*?^\}/m.exec(source);
  assert.ok(match,"Missing agent egress test");
  const shell=`set -euo pipefail
TEST_ROOT="$1"
exec_in() { return 124; }
focused_agent_run() { shift; "$@"; }
hosted_capture_inference_diagnostics() { printf 'diagnostic invoked\\n'; return 1; }
${match[0]}
egress_agent_attempt http://fixture.invalid denied`;
  const result=spawnSync("bash",["-c",shell,"diagnostic-test",directory],{encoding:"utf8"});
  assert.doesNotMatch(match[0],/hosted_agent_provider_diagnostic|\/v1\/chat\/completions/);
  assert.equal(result.status,1);
  assert.match(result.stdout,/diagnostic invoked/);
  assert.match(result.stderr,/OpenClaw agent tool invocation failed \(exit 124\)/);
});

test("focused agent timing preserves output and failures without recording command data", {skip: process.platform !== "linux"}, context => {
  const {directory}=fixture(context);
  const source=fs.readFileSync(fileURLToPath(new URL("./openshell-integration-test.sh",import.meta.url)),"utf8");
  const match=/^focused_agent_run\(\) \{[\s\S]*?^\}/m.exec(source);
  assert.ok(match,"Missing focused agent timing wrapper");
  const shell=`set -euo pipefail
HOSTED_FOCUSED_DIAGNOSTIC=1 HOSTED_REPORT_DIR="$1"
${match[0]}
result="$(focused_agent_run LIVE-35 bash -c 'printf unchanged')"
[[ "$result" == unchanged ]]
if focused_agent_run LIVE-40 bash -c 'exit 124'; then exit 1; else [[ "$?" == 124 ]]; fi`;
  const result=spawnSync("bash",["-c",shell,"timing-test",directory],{encoding:"utf8"});
  assert.equal(result.status,0,result.stderr);
  const records=fs.readFileSync(path.join(directory,"agent-timings.jsonl"),"utf8").trim().split("\n").map(JSON.parse);
  assert.deepEqual(records.map(item=>[item.case,item.exitCode]),[["LIVE-35",0],["LIVE-40",124]]);
  assert.ok(records.every(item=>Number.isFinite(item.durationMs) && item.durationMs>=0));
  assert.doesNotMatch(JSON.stringify(records),/unchanged|bash/);
});

test("dcode diagnostics select newest regular log tails and bound their output", {skip: process.platform !== "linux"}, context => {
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
  assert.doesNotMatch(result.stdout, /log-[1-4]|END-1|log_link/);
  for (const i of [2, 3, 4]) assert.match(result.stdout, new RegExp(`END-${i}`));
  assert.ok(result.stdout.indexOf("END-4") < result.stdout.indexOf("END-3"));
  assert.ok(result.stdout.indexOf("END-3") < result.stdout.indexOf("END-2"));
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