// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
// Checks that an agent inside a sandbox image can run under this installer before any
// OpenShell resource is created. Runs agent-probe.sh in a throwaway container with no
// network, then judges its facts against agent-compat.json.
// Usage: node agent-preflight.mjs --agent A --image I --model M --endpoint E [--source built|byo] [--record FILE]
// HARNESS_ALLOW_UNTESTED_AGENT=1 accepts a version or config schema that is not in the table.
import fs from "node:fs";
import path from "node:path";
import {execFileSync} from "node:child_process";
import {fileURLToPath} from "node:url";
import {parseArgs} from "node:util";

const here = path.dirname(fileURLToPath(import.meta.url));
const {values: opt} = parseArgs({options: {
  agent: {type: "string"}, image: {type: "string"}, model: {type: "string"}, endpoint: {type: "string"},
  source: {type: "string", default: "built"}, record: {type: "string"}
}});
for (const key of ["agent", "image", "model", "endpoint"])
  if (!opt[key]) throw Error(`Missing --${key}`);
const compat = JSON.parse(fs.readFileSync(path.join(here, "agent-compat.json"), "utf8"));
const entry = Object.hasOwn(compat, opt.agent) ? compat[opt.agent] : undefined;
if (!entry) throw Error(`Unsupported sandbox agent: ${opt.agent}`);
const allowUntested = process.env.HARNESS_ALLOW_UNTESTED_AGENT === "1";
// A failed check must not leave the previous image's verdict behind.
if (opt.record) fs.rmSync(opt.record, {force: true});

// The image is untrusted: keep only printable text and a bounded length.
const clean = s => String(s).replace(/[\x00-\x1f\x7f]/g, " ").trim().slice(0, 300);

let raw;
try {
  raw = execFileSync("docker", ["run", "--rm", "-i", "--pull", "never", "--network", "none", "--user", "node",
    "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--entrypoint", "bash", opt.image, "-s", "--",
    opt.agent, opt.model, opt.endpoint, ...entry.runtime_globs],
  {input: fs.readFileSync(path.join(here, "agent-probe.sh")), encoding: "utf8", timeout: 600000,
    maxBuffer: 1 << 20, stdio: ["pipe", "pipe", "pipe"]});
} catch (e) {
  console.error(`  fail  could not run the probe in ${opt.image}; the image needs bash and a 'node' user` +
    (e.stderr ? ` (${clean(e.stderr)})` : ""));
  process.exit(1);
}

const facts = new Map(), globs = {ok: [], missing: []}, missing = [];
for (const line of raw.split("\n")) {
  const eq = line.indexOf("=");
  if (eq < 1) continue;
  const key = line.slice(0, eq), value = clean(line.slice(eq + 1));
  if (key === "missing") missing.push(value);
  else if (key === "glob_ok") globs.ok.push(value);
  else if (key === "glob_missing") globs.missing.push(value);
  else facts.set(key, value);
}

function versionOf(line) {
  const token = entry.version_token === "last" ? line.split(/\s+/).at(-1).replace(/^v/, "") : line.match(/\d+(?:\.\d+)+/)?.[0];
  return token && /^\d+(?:\.\d+)+/.test(token) ? token : "";
}

const problems = [], untested = [], notes = [], warnings = [];
const globToRegExp = g => new RegExp("^" + g.replace(/[.+^$(){}|[\]\\?]/g, "\\$&").replace(/\*/g, "[^/]*") + "$");
if (facts.get("user") !== "node") problems.push(`the image runs as '${facts.get("user") ?? "?"}', not 'node'`);
for (const m of missing) problems.push(`missing in the image: ${m}`);
const version = versionOf(facts.get("version") ?? "");
if (!missing.length) {
  if (!version) problems.push(`could not read the agent version from '${facts.get("version") ?? ""}'`);
  else if (entry.versions.includes(version)) notes.push(`version ${version} is tested`);
  else untested.push(`version ${version} is not in the tested set (${entry.versions.join(", ")})`);
  for (const g of globs.missing) problems.push(`no file matches ${g}; the sandbox policy would not cover the agent's runtime`);
  // The policy is keyed by the binary that opens the connection, so the interpreter itself must be covered.
  const runtime = facts.get("runtime") ?? "";
  if (!runtime || /\/(?:ba|da|a)?sh$/.test(runtime))
    warnings.push("could not tell which interpreter the agent runs on; sandbox policy coverage of it is unchecked");
  else if (!entry.interpreter_globs.some(g => globToRegExp(g).test(runtime)))
    problems.push(`the agent runs on ${runtime}, which the sandbox policy does not cover (${entry.interpreter_globs.join(", ")})` +
      (entry.interpreter_hint ? `; ${entry.interpreter_hint}` : ""));
  if (entry.langgraph_api_series) {
    const lg = facts.get("langgraph_api") ?? "";
    const minor = v => v.split(".").slice(0, 2).map(n => parseInt(n, 10) || 0);
    const older = s => { const [a, b] = [minor(lg), minor(s)]; return a[0] < b[0] || (a[0] === b[0] && a[1] < b[1]); };
    if (!lg) untested.push("could not read the langgraph-api version");
    else if (entry.langgraph_api_series.every(older))
      untested.push(`langgraph-api ${lg} is older than the validated ${entry.langgraph_api_series[0]} series`);
    else if (!entry.langgraph_api_series.some(s => lg === s || lg.startsWith(`${s}.`)))
      problems.push(`langgraph-api ${lg} does not work in the sandbox (OpenShell denies its internal gRPC connection); ` +
        `install Deep Agents Code with UV_CONSTRAINT pointing at a file containing 'langgraph-api==${entry.langgraph_api_series[0]}.*'`);
    else notes.push(`langgraph-api ${lg} is tested`);
  }
  if (opt.agent === "hermes") {
    if (facts.get("config_dry_run") !== "ok")
      problems.push(`the model configuration step failed against this Hermes${facts.has("detail") ? `: ${facts.get("detail")}` : ""}`);
    else {
      const schemaText = facts.get("config_schema") ?? "";
      const schema = /^\d+$/.test(schemaText) ? Number(schemaText) : null;
      if (schema === null) problems.push("could not read the Hermes config schema after staging");
      else if (entry.config_schemas.includes(schema)) notes.push(`config schema ${schema} is tested`);
      else untested.push(`config schema ${schema} is not in the tested set (${entry.config_schemas.join(", ")})`);
    }
  }
}

for (const n of notes) console.log(`  ok    ${n}`);
if (!problems.length && !untested.length) console.log(`  ok    ${opt.agent} in ${opt.image} can run under this installer`);
for (const w of warnings) console.log(`  warn  ${w}`);
for (const u of untested) console.log(`  ${allowUntested ? "warn" : "fail"}  ${u}`);
for (const p of problems) console.log(`  fail  ${p}`);
if (untested.length && !allowUntested) console.log("        Set HARNESS_ALLOW_UNTESTED_AGENT=1 to run an untested agent anyway.");
if (problems.length || (untested.length && !allowUntested)) process.exit(1);
if (opt.record)
  fs.writeFileSync(opt.record, JSON.stringify({
    agent: opt.agent, image: opt.image, source: opt.source, version,
    config_schema: /^\d+$/.test(facts.get("config_schema") ?? "") ? Number(facts.get("config_schema")) : null,
    verdict: untested.length ? "untested-accepted" : "tested", checked_at: new Date().toISOString()
  }, null, 2), {mode: 0o600});
