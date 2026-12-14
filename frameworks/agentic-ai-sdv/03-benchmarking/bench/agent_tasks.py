# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Load YAML scenarios, resolve fixtures, build Hermes message payloads."""
from __future__ import annotations

import hashlib
import itertools
import json
import os
import re

import yaml

from . import agent_config as cfg

_PLACEHOLDER = re.compile(r"\{(\w+)\}")


def repo_root():
    return cfg.ROOT


def load_config(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    includes = data.get("include") or []
    if includes:
        base = os.path.dirname(os.path.abspath(path))
        scenarios = list(data.get("scenarios") or [])
        for inc in includes:
            inc_path = inc if os.path.isabs(inc) else os.path.join(base, inc)
            with open(inc_path, encoding="utf-8") as f:
                part = yaml.safe_load(f) or {}
            scenarios.extend(part.get("scenarios") or [])
        data["scenarios"] = scenarios
    return data


def list_scenario_ids(config: dict) -> list[str]:
    return [
        s["id"]
        for s in config.get("scenarios") or []
        if s.get("enabled", True) and "id" in s
    ]


def _read_content(entry: dict, base_dir: str) -> str:
    if "file" in entry:
        path = entry["file"]
        if not os.path.isabs(path):
            path = os.path.join(base_dir, path)
        with open(path, encoding="utf-8") as f:
            return f.read()
    return entry.get("content") or ""


def resolve_image_paths(image_dir: str, n_images: int) -> list[str]:
    if not os.path.isabs(image_dir):
        image_dir = os.path.join(repo_root(), image_dir)
    if not os.path.isdir(image_dir):
        return []
    names = sorted(
        f
        for f in os.listdir(image_dir)
        if f.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".pdf"))
    )
    picked = names[: max(0, int(n_images))]
    return [os.path.join(image_dir, n) for n in picked]


def resolve_repo_path(fixtures: dict, repo_profile: str) -> str:
    profile = (
        repo_profile
        or fixtures.get("repo_profile")
        or "small"
    )
    sub = fixtures.get("repo_dir") or f"fixtures/code_repair/{profile}"
    path = sub if os.path.isabs(sub) else os.path.join(repo_root(), sub)
    return os.path.abspath(path)


def format_template(text: str, variables: dict) -> str:
    def repl(match):
        key = match.group(1)
        if key not in variables:
            return match.group(0)
        val = variables[key]
        if isinstance(val, list):
            return "\n".join(str(v) for v in val)
        return str(val)

    return _PLACEHOLDER.sub(repl, text)


def resolve_setup(scenario: dict, variables: dict) -> dict | None:
    """Normalize a scenario ``setup`` hook, filling in {placeholders}.

    Returns ``{"command": <str|list>, "cwd": <str|None>}`` or ``None`` when the
    scenario has no setup hook. The hook runs once before each matrix run to put
    fixtures into a known state (e.g. rebuild the code_repair git repo)."""
    setup = scenario.get("setup")
    if not setup:
        return None
    if not isinstance(setup, dict):
        return None
    command = setup.get("command")
    if not command:
        return None
    if isinstance(command, list):
        command = [format_template(str(tok), variables) for tok in command]
    else:
        command = format_template(str(command), variables)
    cwd = setup.get("cwd")
    if cwd:
        cwd = format_template(str(cwd), variables)
    return {"command": command, "cwd": cwd}


def matrix_cells(matrix: dict) -> list[dict]:
    if not matrix:
        return [{}]
    keys = sorted(matrix.keys())
    values = [
        matrix[k] if isinstance(matrix[k], list) else [matrix[k]] for k in keys
    ]
    return [dict(zip(keys, combo)) for combo in itertools.product(*values)]


def build_context(scenario: dict, cell: dict, run_id: str) -> dict:
    fixtures = scenario.get("fixtures") or {}
    n_images = cell.get("n_images", fixtures.get("default_n_images", 1))
    cpu_threads = cell.get("cpu_threads", fixtures.get("default_cpu_threads", 1))
    repo_profile = cell.get("repo_profile", fixtures.get("repo_profile", "small"))

    image_dir_key = fixtures.get("image_dir", "fixtures/ocr/images")
    if not os.path.isabs(image_dir_key):
        image_dir_abs = os.path.abspath(os.path.join(repo_root(), image_dir_key))
    else:
        image_dir_abs = os.path.abspath(image_dir_key)
    image_dir = image_dir_abs.rstrip("/") + "/"

    image_paths = resolve_image_paths(
        fixtures.get("image_dir", "fixtures/ocr/images"), int(n_images)
    )
    repo_path = resolve_repo_path(fixtures, repo_profile)

    # Generic per-run working directory (e.g. the fixtures/tier2 scenarios).
    # The setup hook seeds it; the prompt references it via {workspace_dir}.
    workspace_dir = fixtures.get("workspace_dir")
    if workspace_dir and not os.path.isabs(workspace_dir):
        workspace_dir = os.path.abspath(os.path.join(repo_root(), workspace_dir))

    video_path = fixtures.get("video_path")
    if video_path and not os.path.isabs(video_path):
        video_path = os.path.abspath(os.path.join(repo_root(), video_path))

    variables = {
        "run_id": run_id,
        "n_images": int(n_images),
        "cpu_threads": int(cpu_threads),
        "repo_profile": repo_profile,
        "image_dir": image_dir,
        "image_paths": image_paths,
        "image_paths_inline": "\n".join(image_paths),
        "repo_path": repo_path,
        "workspace_dir": workspace_dir,
        "video_path": video_path,
    }
    for key, val in fixtures.items():
        if key not in variables and isinstance(val, (str, int, float, bool)):
            variables[key] = val
    variables.update(cell)
    return variables


def build_messages(scenario: dict, variables: dict, config_dir: str) -> list[dict]:
    messages = []
    for entry in scenario.get("messages") or []:
        role = entry.get("role", "user")
        raw = _read_content(entry, config_dir)
        content = format_template(raw, variables)
        messages.append({"role": role, "content": content})
    return messages


def prompt_fingerprint(messages: list[dict]) -> str:
    blob = json.dumps(messages, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def expand_runs(config: dict, scenario_filter: list[str] | None, config_path: str):
    """Yield run specs: scenario_id, rep, cell, messages, variables, timeout_sec."""
    config_dir = os.path.dirname(os.path.abspath(config_path))
    defaults = config.get("defaults") or {}
    reps = int(defaults.get("reps", cfg.DEFAULT_REPS))
    global_timeout = int(defaults.get("timeout_sec", cfg.TIMEOUT_SEC))

    for scenario in config.get("scenarios") or []:
        sid = scenario["id"]
        if not scenario.get("enabled", True):
            continue
        if scenario_filter and sid not in scenario_filter:
            continue
        timeout = int(scenario.get("timeout_sec", global_timeout))
        matrix = scenario.get("matrix") or {}
        for cell in matrix_cells(matrix):
            for rep in range(1, reps + 1):
                run_id = f"{sid}-r{rep}-{_cell_slug(cell)}"
                variables = build_context(scenario, cell, run_id)
                messages = build_messages(scenario, variables, config_dir)
                yield {
                    "scenario_id": sid,
                    "rep": rep,
                    "cell": cell,
                    "messages": messages,
                    "variables": variables,
                    "timeout_sec": timeout,
                    "prompt_hash": prompt_fingerprint(messages),
                    "description": scenario.get("description"),
                    "setup": resolve_setup(scenario, variables),
                }


def _cell_slug(cell: dict) -> str:
    if not cell:
        return "default"
    parts = [f"{k}{v}" for k, v in sorted(cell.items())]
    return "-".join(parts).replace(" ", "_")[:80]


def validate_config(config: dict, config_path: str) -> list[str]:
    errors = []
    scenarios = config.get("scenarios") or []
    if not scenarios:
        errors.append("no scenarios defined")
        return errors
    config_dir = os.path.dirname(os.path.abspath(config_path))
    for scenario in scenarios:
        if "id" not in scenario:
            errors.append("scenario missing id")
            continue
        sid = scenario["id"]
        if not scenario.get("messages"):
            errors.append(f"{sid}: no messages")
        for entry in scenario.get("messages") or []:
            if "content" not in entry and "file" not in entry:
                errors.append(f"{sid}: message missing content or file")
            if "file" in entry:
                path = entry["file"]
                if not os.path.isabs(path):
                    path = os.path.join(config_dir, path)
                if not os.path.isfile(path):
                    errors.append(f"{sid}: missing prompt file {path}")
        fixtures = scenario.get("fixtures") or {}
        if fixtures.get("image_dir"):
            matrix = scenario.get("matrix") or {}
            n_list = matrix.get("n_images") or [1]
            n = max(int(x) for x in n_list)
            paths = resolve_image_paths(fixtures["image_dir"], n)
            if not paths:
                errors.append(f"{sid}: no images under {fixtures['image_dir']}")
        setup = scenario.get("setup")
        if setup is not None and (
            not isinstance(setup, dict) or not setup.get("command")
        ):
            errors.append(f"{sid}: setup must be a mapping with a 'command'")
        # Generic workspace scenarios (e.g. fixtures/tier2): the working dir is
        # created by the setup hook at run time, so validate the seed template.
        template = fixtures.get("workspace_template")
        if template:
            tmpl = template if os.path.isabs(template) else os.path.join(
                repo_root(), template
            )
            if not os.path.isdir(tmpl):
                errors.append(f"{sid}: workspace_template not found: {tmpl}")
        if fixtures.get("repo_profile") or fixtures.get("repo_dir"):
            profile = fixtures.get("repo_profile", "small")
            if setup:
                # The working repo is (re)created by the setup hook at run time,
                # so validate the pristine template instead of the work dir.
                tmpl = os.path.join(
                    repo_root(), f"fixtures/code_repair/{profile}"
                )
                if not os.path.isdir(tmpl):
                    errors.append(f"{sid}: template repo not found: {tmpl}")
            else:
                rp = resolve_repo_path(fixtures, profile)
                if not os.path.isdir(rp):
                    errors.append(f"{sid}: repo path not found: {rp}")
    return errors
