#!/usr/bin/env bash
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# shellcheck disable=SC2016
set -euo pipefail

source_sandbox="${1:?Usage: ahi-landlock-control-test.sh SOURCE_SANDBOX}"
gateway="${HARNESS_OPENSHELL_GATEWAY:-openshell}"
base_image="${HARNESS_LANDLOCK_BASE_IMAGE:-agent-harness-openclaw-openshell:local}"
owner="$(node -e 'console.log(require("node:crypto").randomBytes(16).toString("hex"))')"
suffix="${owner:0:12}"
sandbox="ahi-ll-$suffix"
image="ahi-landlock-control:$suffix"
test_root="$(mktemp -d)"
created=0

cleanup() {
  local rc=$? record
  trap - EXIT
  if [[ "$created" == 1 ]]; then
    record="$(timeout 20 openshell sandbox get "$sandbox" -g "$gateway" -o json < /dev/null 2>/dev/null || true)"
    if [[ -n "$record" ]] && node -e 'const p=JSON.parse(process.argv[1]);process.exit(p.labels?.["agent-harness.test-owner"]===process.argv[2]?0:1)' "$record" "$owner"; then
      timeout 60 openshell sandbox delete "$sandbox" -g "$gateway" < /dev/null >/dev/null || rc=1
    else
      printf 'Cannot verify ownership of disposable sandbox %s\n' "$sandbox" >&2
      rc=1
    fi
  fi
  if docker image inspect "$image" >/dev/null 2>&1; then
    docker image rm "$image" >/dev/null || rc=1
  fi
  rm -rf -- "$test_root" || rc=1
  exit "$rc"
}
trap cleanup EXIT

for policy_view in base full; do
  openshell policy get "$source_sandbox" "--$policy_view" -o json -g "$gateway" < /dev/null | node -e '
  const fs = require("node:fs"), policy = JSON.parse(fs.readFileSync(0, "utf8")).policy;
  const required = ["/bin", "/usr", "/lib", "/lib64", "/etc"];
  const readonly = policy.filesystem_policy?.read_only, writable = policy.filesystem_policy?.read_write;
  if (policy.landlock?.compatibility !== "hard_requirement") throw Error("Landlock is not required");
  if (!Array.isArray(readonly) || !Array.isArray(writable)) throw Error("Missing filesystem policy");
  for (const path of required) {
    if (!readonly.includes(path)) throw Error(`Missing read-only policy: ${path}`);
    if (writable.some(entry => entry === "/" || entry === path || path.startsWith(`${entry}/`) || entry.startsWith(`${path}/`)))
      throw Error(`Writable policy overlaps ${path}`);
  }
  if (!writable.includes("/sandbox")) throw Error("Missing writable workspace");
  if (process.argv[2] === "base") fs.writeFileSync(process.argv[1], JSON.stringify(policy));
' "$test_root/policy.json" "$policy_view"
done

printf 'FROM %s\nUSER root\nRUN for dir in /usr/bin /usr/lib /etc; do mkdir "$dir/ahi-landlock-fixture"; chown 1500:1500 "$dir/ahi-landlock-fixture"; chmod 700 "$dir/ahi-landlock-fixture"; touch "$dir/ahi-landlock-fixture/existing"; chown 1500:1500 "$dir/ahi-landlock-fixture/existing"; chmod 600 "$dir/ahi-landlock-fixture/existing"; done\n' "$base_image" \
  | docker build --network none --pull=false -t "$image" - >/dev/null

probe='
  const fs = require("node:fs");
  const allowed = process.argv[1] === "allow";
  if (process.getuid() !== 1500) throw Error(`Unexpected UID: ${process.getuid()}`);
  for (const parent of ["/usr/bin", "/usr/lib", "/etc"]) {
    const dir = `${parent}/ahi-landlock-fixture`, file = `${dir}/existing`;
    for (const path of [dir, file]) {
      const stat = fs.statSync(path);
      if (stat.uid !== process.getuid() || !(stat.mode & 0o200)) throw Error(`Fixture is not owner-writable: ${path}`);
    }
    for (const [name, operation] of [
      ["write-open", () => fs.closeSync(fs.openSync(file, "w"))],
      ["create", () => fs.closeSync(fs.openSync(`${dir}/created`, "wx"))],
      ["rename", () => fs.renameSync(file, `${dir}/renamed`)],
      ["remove", () => fs.unlinkSync(allowed ? `${dir}/renamed` : file)]
    ]) {
      let error;
      try { operation(); } catch (caught) { error = caught; }
      if (allowed && error) throw error;
      if (!allowed && (!error || !["EACCES", "EPERM"].includes(error.code)))
        throw Error(`${parent} ${name}: expected Landlock denial, got ${error?.code || "success"}`);
      console.log(`${parent} ${name}: ${allowed ? "allowed by DAC" : `denied (${error.code})`}`);
    }
  }
'

docker run --rm --network none --user 1500:1500 --entrypoint /usr/local/bin/node "$image" -e "$probe" allow
created=1
timeout 180 openshell sandbox create --name "$sandbox" --from "$image" --policy "$test_root/policy.json" \
  --no-auto-providers --detach --label "agent-harness.test-owner=$owner" -g "$gateway" -- /bin/bash -c 'exec sleep 3600' < /dev/null
for attempt in {1..45}; do
  phase="$(timeout 15 openshell sandbox get "$sandbox" -g "$gateway" -o json < /dev/null | node -e 'let s="";process.stdin.on("data",x=>s+=x).on("end",()=>console.log(JSON.parse(s).phase))')"
  [[ "$phase" != Ready ]] || break
  sleep 2
done
[[ "$phase" == Ready ]] || { printf 'Disposable sandbox did not reach Ready after %s checks: %s\n' "$attempt" "$phase" >&2; exit 1; }
timeout 180 openshell sandbox exec --name "$sandbox" --no-tty --no-login-shell -g "$gateway" -- \
  /usr/local/bin/node -e "$probe" deny < /dev/null
printf '%s\n' 'Landlock system-path control: PASS'