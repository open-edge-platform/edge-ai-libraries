// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
// Config half of `./install.sh mcp` and `./install.sh skill`. Run on the host
// (Deep Agents Code MCP, all skills) or piped into an OpenShell sandbox with
// `node --input-type=module - <command> <agent> ...`.
import fs from "node:fs";
import path from "node:path";
import {randomUUID} from "node:crypto";
import {execFileSync} from "node:child_process";

process.on("uncaughtException", error => {
  console.error(`Error: ${error.message}`);
  process.exit(1);
});

const [command, agent, ...args] = process.argv.slice(2);
const home = process.env.HOME;
if (!home || !path.isAbsolute(home)) throw Error("HOME must be an absolute path");

const agents = ["hermes", "openclaw", "deepagents-code"];
const hermesRoot = process.env.HERMES_HOME || path.join(home, ".hermes");
const dcodeRoot = process.env.DEEPAGENTS_HOME || path.join(home, ".deepagents");
const openclawRoot = process.env.OPENCLAW_STATE_DIR || path.join(home, ".openclaw");
const hermesBin = process.env.HERMES_BIN || path.join(home, ".local", "bin", "hermes");
// Deep Agents Code reads skills from its default agent's directory.
const skillsDirs = {
  hermes: path.join(hermesRoot, "skills"),
  openclaw: path.join(openclawRoot, "skills"),
  "deepagents-code": path.join(dcodeRoot, "agent", "skills")
};
const mcpName = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const skillName = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;

function refuseSymlink(file) {
  try {
    if (fs.lstatSync(file).isSymbolicLink()) throw Error(`Refusing to write through a symlink: ${file}`);
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
  }
}

function writeFile(file, content) {
  refuseSymlink(file);
  fs.mkdirSync(path.dirname(file), {recursive: true, mode: 0o700});
  const tmp = `${file}.${randomUUID()}.tmp`;
  fs.writeFileSync(tmp, content, {mode: 0o600, flag: "wx"});
  try {
    fs.renameSync(tmp, file);
  } finally {
    fs.rmSync(tmp, {force: true});
  }
}

function readJsonObject(file) {
  let text;
  try {
    text = fs.readFileSync(file, "utf8");
  } catch (error) {
    if (error.code === "ENOENT") return {};
    throw error;
  }
  let data;
  try {
    data = JSON.parse(text);
  } catch {
    throw Error(`${file} is not valid JSON; fix or remove it first`);
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) throw Error(`${file} must contain a JSON object`);
  return data;
}

function validName(value) {
  if (!mcpName.test(value ?? "")) throw Error("Invalid MCP server name: use letters, digits, '_' and '-' (max 64)");
  return value;
}

function validUrl(value) {
  let url;
  try {
    url = new URL(value);
  } catch {
    throw Error("Invalid MCP URL");
  }
  if (!["http:", "https:"].includes(url.protocol) || url.username || url.password || /[\s\x00-\x1f]/.test(value))
    throw Error("Invalid MCP URL: expected http(s)://host[:port]/path without credentials");
  return value;
}

function ownMap(parent, key) {
  if (parent[key] === undefined) parent[key] = {};
  if (!parent[key] || typeof parent[key] !== "object" || Array.isArray(parent[key]))
    throw Error(`'${key}' in the agent configuration must be an object`);
  return parent[key];
}

// Hermes's YAML tooling lives in its own Python environment, so it is read and written through that runtime.
function editHermesYaml(file, mutate) {
  const options = {encoding: "utf8", env: {...process.env, HERMES_HOME: hermesRoot}};
  const runtime = JSON.parse(execFileSync(hermesBin, ["--print-runtime-command"], options));
  if (!Array.isArray(runtime) || typeof runtime[0] !== "string" || !path.isAbsolute(runtime[0]))
    throw Error("Invalid Hermes Python runtime command");
  const python = runtime[0];
  const bootstrap = `import sys; sys.path.insert(0, ${JSON.stringify(path.join(hermesRoot, "hermes-agent"))}); ` +
    "import hermes_bootstrap; import hermes_yaml as yaml; ";
  const config = fs.existsSync(file) ? JSON.parse(execFileSync(python, ["-I", "-c", bootstrap +
    "import json; print(json.dumps(yaml.safe_load(open(sys.argv[1]))))", file], options)) ?? {} : {};
  if (typeof config !== "object" || Array.isArray(config)) throw Error("Invalid Hermes configuration");
  const result = mutate(config);
  if (result === false) return result;
  const text = execFileSync(python, ["-I", "-c", bootstrap +
    "import json; print(yaml.safe_dump(json.load(sys.stdin), sort_keys=False), end='')"],
  {...options, input: JSON.stringify(config)});
  writeFile(file, text);
  return result;
}

// mutate(servers, entry) edits an agent's MCP server map; returning false means nothing changed and nothing is written.
function editMcp(target, mutate, removing = false) {
  if (target === "hermes") {
    return editHermesYaml(path.join(hermesRoot, "config.yaml"), config => mutate(ownMap(config, "mcp_servers"), {
      transport: "streamable-http", enabled: true, connect_timeout: 15, timeout: 120
    }));
  }
  const file = target === "openclaw" ? path.join(openclawRoot, "openclaw.json") : path.join(dcodeRoot, ".mcp.json");
  // Creating openclaw.json here would make the sandbox's first start skip its default model and gateway config.
  if (target === "openclaw" && !fs.existsSync(file)) {
    if (removing) return false;
    throw Error(`${file} does not exist yet; wait for OpenClaw to finish its first start and retry`);
  }
  const data = readJsonObject(file);
  const servers = target === "openclaw" ? ownMap(ownMap(data, "mcp"), "servers") : ownMap(data, "mcpServers");
  // Deep Agents Code reads user-level .mcp.json as trusted; project-level files need approval.
  const result = mutate(servers, target === "openclaw" ? {} : {type: "http"});
  if (result !== false) writeFile(file, `${JSON.stringify(data, null, 2)}\n`);
  return result;
}

function assertPlainTree(dir, totals = {files: 0, bytes: 0}) {
  for (const entry of fs.readdirSync(dir, {withFileTypes: true})) {
    const file = path.join(dir, entry.name);
    if (entry.isSymbolicLink()) throw Error(`Refusing symbolic link in skill: ${file}`);
    if (entry.isDirectory()) assertPlainTree(file, totals);
    else if (entry.isFile()) {
      totals.files += 1;
      totals.bytes += fs.statSync(file).size;
    } else throw Error(`Unsupported file type in skill: ${file}`);
    if (totals.files > 2000 || totals.bytes > 64 * 1024 * 1024)
      throw Error("Skill is too large (limit: 2000 files, 64 MiB)");
  }
}

function validSkillName(value) {
  if (!skillName.test(value ?? "") || value.includes("..")) throw Error(`Invalid skill name: ${value}`);
  return value;
}

function skillsDir() {
  return skillsDirs[agent];
}

if (!agents.includes(agent)) throw Error(`Unsupported agent '${agent}' (expected ${agents.join(", ")})`);

switch (command) {
  case "mcp-set": {
    const [name, url] = args;
    editMcp(agent, (servers, entry) => {
      // A url-only OpenClaw entry defaults to SSE, which a Streamable HTTP server answers with 405.
      servers[validName(name)] = agent === "openclaw"
        ? {url: validUrl(url), transport: "streamable-http"}
        : {...entry, url: validUrl(url)};
    });
    console.log("set");
    break;
  }
  case "mcp-unset": {
    const [name] = args;
    const removed = editMcp(agent, servers => {
      if (!Object.hasOwn(servers, validName(name))) return false;
      delete servers[name];
      return true;
    }, true);
    console.log(removed ? "removed" : "absent");
    break;
  }
  case "skill-install": {
    const source = path.resolve(args[0] ?? "");
    const name = validSkillName(path.basename(source));
    if (!fs.lstatSync(source).isDirectory()) throw Error(`Skill path must be a real directory: ${source}`);
    if (!fs.lstatSync(path.join(source, "SKILL.md"), {throwIfNoEntry: false})?.isFile())
      throw Error(`${source} must contain a SKILL.md file`);
    assertPlainTree(source);
    const root = skillsDir();
    const dest = path.join(root, name);
    fs.mkdirSync(root, {recursive: true, mode: 0o700});
    if (fs.lstatSync(dest, {throwIfNoEntry: false})) throw Error(`A skill named '${name}' already exists at ${dest}; remove it first.`);
    // Copy beside the destination first so a partial copy is never mistaken for an installed skill.
    const tmp = path.join(root, `.${name}.${randomUUID()}.tmp`);
    try {
      fs.cpSync(source, tmp, {recursive: true, errorOnExist: true, force: false});
      fs.renameSync(tmp, dest);
    } finally {
      fs.rmSync(tmp, {recursive: true, force: true});
    }
    console.log(dest);
    break;
  }
  case "skill-list": {
    const root = skillsDir();
    const entries = fs.existsSync(root) ? fs.readdirSync(root, {withFileTypes: true}) : [];
    for (const entry of entries)
      if (!entry.name.startsWith(".") && (entry.isDirectory() || entry.isSymbolicLink())) console.log(entry.name);
    break;
  }
  case "skill-remove": {
    const dest = path.join(skillsDir(), validSkillName(args[0]));
    if (!fs.lstatSync(dest, {throwIfNoEntry: false})) throw Error(`No skill named '${args[0]}' at ${dest}.`);
    fs.rmSync(dest, {recursive: true, force: true});
    console.log("removed");
    break;
  }
  default:
    throw Error(`Unknown command '${command}'`);
}
