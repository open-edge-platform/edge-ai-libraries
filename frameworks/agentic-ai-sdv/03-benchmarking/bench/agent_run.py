# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Tier 2 agent E2E benchmark orchestrator (Hermes gateway)."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess  # nosec B404 # required for operator-configured fixture setup
import sys
import time

import aiohttp

from . import agent_client, agent_config as cfg, agent_report, agent_tasks


def _apply_config_defaults(config: dict):
    d = config.get("defaults") or {}
    if d.get("gateway_url"):
        base = str(d["gateway_url"]).rstrip("/")
        if not base.endswith("/v1"):
            base = base + "/v1"
        cfg.GATEWAY_BASE = base
        cfg.GATEWAY_ORIGIN = base[:-3]
    if d.get("cooldown_sec") is not None:
        cfg.COOLDOWN_SEC = float(d["cooldown_sec"])
    if d.get("timeout_sec") is not None:
        cfg.TIMEOUT_SEC = int(d["timeout_sec"])


def _parse_args(argv):
    p = argparse.ArgumentParser(
        description="Agent E2E benchmark via Hermes gateway (Tier 2)"
    )
    p.add_argument(
        "--config",
        default=cfg.DEFAULT_CONFIG,
        help="YAML scenario config (default: agent_bench.yaml or BENCH_AGENT_CONFIG)",
    )
    p.add_argument(
        "--scenario",
        action="append",
        dest="scenarios",
        help="Run only these scenario ids (repeatable)",
    )
    p.add_argument(
        "--list-scenarios",
        action="store_true",
        help="Print enabled scenario ids and exit",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate config and print first resolved prompt per scenario (no HTTP)",
    )
    p.add_argument(
        "--preflight-only",
        action="store_true",
        help="Check gateway /health and /v1/models only",
    )
    return p.parse_args(argv)


async def _preflight(session):
    health_ok, health_detail = await agent_client.check_health(session)
    models_ok, models_data = await agent_client.list_models(session)
    if models_ok:
        models_detail = None
        models = models_data
    else:
        models_detail = models_data
        models = []
    return {
        "health_ok": health_ok,
        "health_detail": health_detail,
        "models_ok": models_ok,
        "models": models,
        "models_detail": models_detail,
        "gateway_url": cfg.GATEWAY_BASE,
    }


def _write_outputs(res: dict):
    agent_report.attach_summary(res)
    with open(cfg.RESULTS_JSON, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=2)
    with open(cfg.REPORT_MD, "w", encoding="utf-8") as f:
        f.write(agent_report.build_report(res))
    print(f"Wrote {cfg.RESULTS_JSON}")
    print(f"Wrote {cfg.REPORT_MD}")
    art_dir = res.get("response_artifacts_dir")
    if art_dir:
        print(f"Wrote response artifacts under {art_dir}")


def _artifact_session_dir(generated_at: str) -> str | None:
    if not cfg.SAVE_RESPONSE:
        return None
    stamp = generated_at.replace("-", "").replace(":", "").replace(" ", "_")
    path = os.path.join(cfg.RESPONSE_ARTIFACTS_ROOT, stamp)
    os.makedirs(path, exist_ok=True)
    return path


def _artifact_basename(spec: dict) -> str:
    run_id = (spec.get("variables") or {}).get("run_id")
    if run_id:
        return str(run_id).replace("/", "_").replace(" ", "_")
    cell = spec.get("cell") or {}
    parts = [f"{k}{v}" for k, v in sorted(cell.items())]
    slug = "-".join(parts) if parts else "default"
    return f"{spec['scenario_id']}_r{spec['rep']}_{slug}"


def _persist_run_artifacts(spec: dict, result, session_dir: str | None) -> str | None:
    """Write prompt + assistant text; return path relative to cfg.ROOT."""
    if not session_dir or result is None:
        return None
    base = _artifact_basename(spec)
    assistant_path = os.path.join(session_dir, f"{base}.assistant.txt")
    prompt_path = os.path.join(session_dir, f"{base}.prompt.txt")

    user_parts = []
    for m in spec.get("messages") or []:
        role = m.get("role", "user")
        user_parts.append(f"--- {role} ---\n{m.get('content', '')}")
    with open(prompt_path, "w", encoding="utf-8") as f:
        f.write("\n\n".join(user_parts))

    text = result.response_text or ""
    with open(assistant_path, "w", encoding="utf-8") as f:
        f.write(text)

    return os.path.relpath(assistant_path, cfg.ROOT)


def _run_record(spec, result=None, skipped=False, skip_reason=None, response_artifact=None):
    rec = {
        "scenario": spec["scenario_id"],
        "rep": spec["rep"],
        "cell": spec["cell"],
        "prompt_hash": spec["prompt_hash"],
        "ok": False,
        "skipped": skipped,
        "skip_reason": skip_reason,
        "e2e_ms": None,
        "first_content_ms": None,
        "completion_tokens": None,
        "tool_results": 0,
        "error": skip_reason,
        "response_artifact": response_artifact,
    }
    if result is not None:
        rec.update(
            {
                "ok": result.ok,
                "e2e_ms": result.e2e_ms,
                "first_content_ms": result.first_content_ms,
                "completion_tokens": result.completion_tokens or None,
                "tool_results": result.tool_results,
                "tool_call_deltas": result.tool_call_deltas,
                "text_len": result.text_len,
                "error": result.error,
                "http_status": result.status_code,
            }
        )
        if spec["scenario_id"] == "task_video_analysis":
            preview = (result.response_text or "").strip()
            rec["response_preview"] = preview[:4000] if preview else None
    return rec


def _run_setup(spec: dict) -> tuple[bool, str | None]:
    """Run a scenario's setup hook (e.g. rebuild the code_repair git repo).

    Returns (ok, error). Setup runs before each matrix run so every run starts
    from an identical fixture state with no manual reset."""
    setup = spec.get("setup")
    if not setup:
        return True, None
    command = setup["command"]
    cwd = setup.get("cwd") or cfg.ROOT
    if not os.path.isabs(cwd):
        cwd = os.path.join(cfg.ROOT, cwd)
    use_shell = isinstance(command, str)
    argv = ["/bin/sh", "-c", command] if use_shell else list(command)
    try:
        proc = subprocess.run(  # nosec B603 # trusted executable scenario config; shell strings are supported
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=cfg.SETUP_TIMEOUT_SEC,
        )
    except subprocess.TimeoutExpired:
        return False, f"setup_timeout after {cfg.SETUP_TIMEOUT_SEC}s"
    except Exception as e:  # noqa: BLE001
        return False, f"setup_error: {e}"
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        return False, f"setup_failed (exit {proc.returncode}): {detail[:500]}"
    out = (proc.stdout or "").strip()
    if out:
        print(f"[agent]   setup: {out.splitlines()[-1]}", flush=True)
    return True, None


async def _execute_matrix(
    config_path: str,
    config: dict,
    scenario_filter,
    preflight,
    artifact_session_dir: str | None,
):
    runs = []
    specs = list(agent_tasks.expand_runs(config, scenario_filter, config_path))
    print(f"[agent] planned runs: {len(specs)} (sequential)", flush=True)
    if not preflight["health_ok"]:
        for spec in specs:
            runs.append(
                _run_record(
                    spec,
                    skipped=True,
                    skip_reason="gateway_unavailable",
                )
            )
        return runs

    connector = aiohttp.TCPConnector(limit=1)
    async with aiohttp.ClientSession(connector=connector) as session:
        for i, spec in enumerate(specs):
            print(
                f"[agent] {spec['scenario_id']} rep={spec['rep']} cell={spec['cell']} ...",
                flush=True,
            )
            setup_ok, setup_err = _run_setup(spec)
            if not setup_ok:
                print(
                    f"[agent] SETUP FAILED {spec['scenario_id']}: {setup_err}",
                    file=sys.stderr,
                    flush=True,
                )
                runs.append(
                    _run_record(spec, skipped=True, skip_reason=setup_err)
                )
                if i + 1 < len(specs):
                    await asyncio.sleep(cfg.COOLDOWN_SEC)
                continue
            result = await agent_client.stream_agent_completion(
                session, spec["messages"], timeout_sec=spec["timeout_sec"]
            )
            artifact = _persist_run_artifacts(spec, result, artifact_session_dir)
            runs.append(_run_record(spec, result=result, response_artifact=artifact))
            if i + 1 < len(specs):
                await asyncio.sleep(cfg.COOLDOWN_SEC)
    return runs


async def async_main(argv):
    args = _parse_args(argv)
    config_path = args.config
    if not os.path.isfile(config_path):
        print(f"Config not found: {config_path}", file=sys.stderr)
        return 1

    config = agent_tasks.load_config(config_path)
    _apply_config_defaults(config)
    errors = agent_tasks.validate_config(config, config_path)
    if errors:
        for e in errors:
            print(f"config error: {e}", file=sys.stderr)
        return 1

    if args.list_scenarios:
        for sid in agent_tasks.list_scenario_ids(config):
            print(sid)
        return 0

    if args.dry_run:
        seen = set()
        for spec in agent_tasks.expand_runs(config, args.scenarios, config_path):
            sid = spec["scenario_id"]
            if sid in seen:
                continue
            seen.add(sid)
            print(f"\n=== scenario: {sid} (first matrix cell, rep 1) ===")
            print(f"prompt_hash: {spec['prompt_hash']}")
            if spec.get("setup"):
                print(f"--- setup (runs before each run) ---")
                print(spec["setup"]["command"])
            for m in spec["messages"]:
                print(f"--- {m['role']} ---")
                print(m["content"][:2000])
                if len(m["content"]) > 2000:
                    print("... [truncated]")
        print(f"\nDry run OK: {len(seen)} scenario(s), gateway not contacted.")
        return 0

    started = time.strftime("%Y-%m-%d %H:%M:%S")
    artifact_session_dir = _artifact_session_dir(started)
    artifact_rel_dir = (
        os.path.relpath(artifact_session_dir, cfg.ROOT)
        if artifact_session_dir
        else None
    )
    connector = aiohttp.TCPConnector(limit=2)
    async with aiohttp.ClientSession(connector=connector) as session:
        preflight = await _preflight(session)

    if args.preflight_only:
        print(json.dumps(preflight, indent=2))
        if preflight["health_ok"] and preflight["models_ok"]:
            return 0
        if cfg.WRITE_ON_PREFLIGHT_FAIL:
            res = {
                "status": "gateway_unavailable"
                if not preflight["health_ok"]
                else "preflight_failed",
                "generated_at": started,
                "gateway_url": cfg.GATEWAY_BASE,
                "preflight": preflight,
                "matrix_runs": [],
            }
            _write_outputs(res)
        return 2 if not preflight["health_ok"] else 1

    if not preflight["health_ok"]:
        status = "gateway_unavailable"
        runs = []
        for spec in agent_tasks.expand_runs(config, args.scenarios, config_path):
            runs.append(
                _run_record(
                    spec, skipped=True, skip_reason="gateway_unavailable"
                )
            )
        res = {
            "status": status,
            "generated_at": started,
            "gateway_url": cfg.GATEWAY_BASE,
            "preflight": preflight,
            "matrix_runs": runs,
            "note": "Matrix skipped — start Hermes gateway and re-run.",
        }
        _write_outputs(res)
        print(
            "Hermes gateway unavailable; wrote skipped run plan to results.",
            file=sys.stderr,
        )
        return 2

    runs = await _execute_matrix(
        config_path, config, args.scenarios, preflight, artifact_session_dir
    )
    ok_all = all(r.get("ok") for r in runs if not r.get("skipped"))
    res = {
        "status": "Pass" if ok_all else "Fail",
        "generated_at": started,
        "gateway_url": cfg.GATEWAY_BASE,
        "preflight": preflight,
        "matrix_runs": runs,
        "response_artifacts_dir": artifact_rel_dir,
    }
    _write_outputs(res)
    print(f"Status: {res['status']}")
    if not ok_all:
        for r in runs:
            if r.get("skipped") or r.get("ok"):
                continue
            err = r.get("error") or "unknown"
            art = r.get("response_artifact") or "—"
            print(
                f"[agent] FAIL {r.get('scenario')} rep={r.get('rep')}: {err} "
                f"(response: {art})",
                file=sys.stderr,
            )
    return 0 if ok_all else 1


def main(argv=None):
    return asyncio.run(async_main(argv or sys.argv[1:]))


if __name__ == "__main__":
    raise SystemExit(main())
