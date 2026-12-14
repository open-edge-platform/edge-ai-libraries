#!/usr/bin/env python3

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Grade the rename_refactor Tier 2 scenario.

Usage:
    python3 grade_rename_refactor.py <workspace_dir> [--template DIR]

Compares the agent's workspace against the pristine fixture
(fixtures/tier2/rename_refactor by default) and checks, per module:

    parses          the file is still valid Python
    old_name_gone   ``parse_can_frame`` no longer appears anywhere in the file
    uses_new_name   telemetry.py defines ``decode_can_frame``; the other modules
                    import or reference it
    only_renamed    mapping the new name back to the old one reproduces the
                    pristine file exactly (no unrelated edits)

plus one workspace-wide check:

    behaviour_same  the public functions of dashboard/trip_log/alerts return
                    the same results as the pristine modules on sample frames

Exit status: 0 when every check passes, 1 otherwise, 2 on usage errors.
"""

from __future__ import annotations

import argparse
import ast
import os
import subprocess  # nosec B404 # required to run fixture probes in a separate interpreter
import sys
from pathlib import Path

OLD = "parse_can_frame"
NEW = "decode_can_frame"
MODULES = ("telemetry.py", "dashboard.py", "trip_log.py", "alerts.py")
DEFAULT_TEMPLATE = Path(__file__).resolve().parent / "fixtures" / "tier2" / "rename_refactor"

# Exercises the modules only through names that the rename must not touch.
PROBE = """
import alerts, dashboard, trip_log
frames = [
    (0x0C1, bytes([0x32, 0xD9])), (0x0C1, bytes([0x13, 0x8D])),
    (0x1A0, bytes([0x00, 0xB4])), (0x2F3, bytes([0x00, 0x9B])),
    (0x2F3, bytes([0x00, 0x5A])), (0x7FF, bytes([0x00, 0x00])),
]
print(repr(dashboard.render_gauges(frames)))
print(repr(sorted(trip_log.summarize(frames).items())))
print(repr(alerts.check(frames)))
"""


def _references_new_name(tree: ast.AST, module: str) -> bool:
    if module == "telemetry.py":
        defs = {n.name for n in ast.walk(tree)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        return NEW in defs and OLD not in defs
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and any(a.name == NEW for a in node.names):
            return True
        if isinstance(node, ast.Attribute) and node.attr == NEW:
            return True
    return False


def check_module(work: Path, pristine: Path) -> dict[str, bool]:
    result = dict.fromkeys(("parses", "old_name_gone", "uses_new_name", "only_renamed"), False)
    if not work.is_file():
        return result
    text = work.read_text(encoding="utf-8", errors="replace")
    result["old_name_gone"] = OLD not in text
    result["only_renamed"] = (
        text.replace(NEW, OLD).rstrip() == pristine.read_text(encoding="utf-8").rstrip()
    )
    try:
        tree = ast.parse(text, filename=str(work))
    except SyntaxError:
        return result
    result["parses"] = True
    result["uses_new_name"] = _references_new_name(tree, work.name)
    return result


def run_probe(directory: Path) -> str | None:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    env.pop("PYTHONPATH", None)
    try:
        proc = subprocess.run(  # nosec B603 # fixed probe in current interpreter; workspace code intentionally executes
            [sys.executable, "-B", "-c", PROBE], cwd=directory, env=env,
            capture_output=True, text=True, timeout=30, check=False,
        )
    except subprocess.TimeoutExpired:
        return None
    return proc.stdout if proc.returncode == 0 else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("workspace_dir", type=Path)
    parser.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE,
                        help="pristine fixture directory (default: %(default)s)")
    args = parser.parse_args()

    workspace = args.workspace_dir.resolve()
    template = args.template.resolve()
    if not workspace.is_dir():
        print(f"Workspace not found: {workspace}", file=sys.stderr)
        return 2
    missing = [m for m in MODULES if not (template / m).is_file()]
    if missing:
        print(f"Template {template} is missing: {', '.join(missing)}", file=sys.stderr)
        return 2

    passed = total = 0
    for module in MODULES:
        print(f"{module}:")
        for name, ok in check_module(workspace / module, template / module).items():
            print(f"  {name:<14} {'PASS' if ok else 'FAIL'}")
            passed += ok
            total += 1

    expected = run_probe(template)
    actual = run_probe(workspace)
    same = expected is not None and actual == expected
    print(f"workspace:\n  {'behaviour_same':<14} {'PASS' if same else 'FAIL'}")
    passed += same
    total += 1

    score = 100.0 * passed / total
    print(f"\nScore: {passed}/{total} checks ({score:.1f}%)")
    print("Result:", "PASS" if passed == total else "FAIL")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
