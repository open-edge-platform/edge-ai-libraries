# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Multi-model benchmark sweep driven by a YAML config.

For each model listed in the config this orchestrator:
  1. runs the configured ``pre_benchmark`` action (e.g. deploying the model);
     this is fully configurable so ``deploy.sh`` can be swapped for any other
     method, or skipped entirely for an already-running server,
  2. polls ``{base_url}/models`` until the served model is ready,
  3. runs ``python -m bench.run_all`` with the right ``BENCH_*`` env vars,
     writing artifacts under ``{output_root}/{id}/``.

The sweep is strictly sequential. Usage::

    python -m bench.sweep --config multi_model_bench.yaml
"""
import os
import sys
import json
import time
import argparse
import subprocess  # nosec B404 # required for operator-configured benchmark actions
import urllib.request
import urllib.error

import yaml


REQUIRED_MODEL_KEYS = ("id", "base_url", "bench_model")


def _die(msg):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def _normalize_action(action, where):
    """Validate an action mapping; return normalized dict or None (skip)."""
    if action in (None, False):
        return None
    if not isinstance(action, dict):
        _die(f"{where} must be a mapping with a 'command' (got {type(action).__name__})")
    command = action.get("command")
    if not command:
        _die(f"{where}.command is required")
    if not isinstance(command, (str, list)):
        _die(f"{where}.command must be a string or a list of args")
    return {"command": command, "cwd": action.get("cwd")}


def load_config(path):
    """Parse and validate the sweep YAML, returning a normalized dict."""
    try:
        with open(path) as fh:
            cfg = yaml.safe_load(fh) or {}
    except FileNotFoundError:
        _die(f"config not found: {path}")
    except yaml.YAMLError as e:
        _die(f"could not parse YAML {path}: {e}")

    paths = cfg.get("paths") or {}
    if not paths.get("benchmark_dir"):
        _die(f"paths.benchmark_dir is required in {path}")
    paths.setdefault("python", ".venv/bin/python")
    paths.setdefault("output_root", "runs")

    global_action = _normalize_action(cfg.get("pre_benchmark", None), "pre_benchmark")

    models = cfg.get("models") or []
    if not models:
        _die(f"no models listed in {path}")
    seen = set()
    for m in models:
        missing = [k for k in REQUIRED_MODEL_KEYS if not m.get(k)]
        if missing:
            _die(f"model entry {m!r} missing key(s): {', '.join(missing)}")
        if m["id"] in seen:
            _die(f"duplicate model id '{m['id']}' in {path}")
        seen.add(m["id"])
        # Resolve the effective action: per-model overrides the global default.
        if "pre_benchmark" in m:
            m["_action"] = _normalize_action(
                m["pre_benchmark"], f"models[{m['id']}].pre_benchmark")
        else:
            m["_action"] = global_action

    # `wait` holds readiness-poll settings; fall back to a legacy `deploy` block.
    wait = cfg.get("wait") or cfg.get("deploy") or {}
    ready_timeout = wait.get("ready_timeout_sec", wait.get("wait_ready_timeout_sec", 7200))
    poll_interval = wait.get("poll_interval_sec", 30)

    return {
        "paths": paths,
        "wait": {"ready_timeout_sec": ready_timeout, "poll_interval_sec": poll_interval},
        "bench_env": {k: str(v) for k, v in (cfg.get("bench_env") or {}).items()},
        "models": models,
    }


def wait_until_ready(base_url, bench_model, timeout_sec, poll_interval_sec):
    """Poll ``{base_url}/models`` until it serves ``bench_model`` (HTTP 200)."""
    url = base_url.rstrip("/") + "/models"
    deadline = time.monotonic() + timeout_sec
    # Bypass any corporate proxy for the local server (mirrors deploy.sh).
    proxy_handler = urllib.request.ProxyHandler({})
    opener = urllib.request.build_opener(proxy_handler)
    attempt = 0
    while True:
        attempt += 1
        served = None
        try:
            with opener.open(url, timeout=10) as resp:
                if resp.status == 200:
                    data = json.load(resp)
                    served = [m.get("id") for m in data.get("data", [])]
                    if bench_model in served:
                        print(f"    ready: {bench_model} served at {base_url}")
                        return True
        except (urllib.error.URLError, OSError, json.JSONDecodeError):
            # The service may not be ready yet; retry and enforce the deadline below.
            pass
        if time.monotonic() >= deadline:
            extra = f" (last saw: {served})" if served else ""
            print(f"    TIMEOUT after {timeout_sec}s waiting for "
                  f"{bench_model} at {base_url}{extra}", file=sys.stderr)
            return False
        print(f"    [{attempt}] not ready yet; sleeping {poll_interval_sec}s"
              f" (served={served})", flush=True)
        time.sleep(poll_interval_sec)


def _resolve_command(command, model):
    """Substitute {placeholders} from the model entry into the command."""
    fields = {k: v for k, v in model.items() if not k.startswith("_")}
    try:
        if isinstance(command, str):
            return command.format(**fields)
        return [str(part).format(**fields) for part in command]
    except KeyError as e:
        _die(f"pre_benchmark command references unknown placeholder {e} "
             f"for model '{model['id']}' (available: {', '.join(sorted(fields))})")


def run_action(action, model, default_cwd, dry_run):
    """Run the resolved pre-benchmark action. Returns True on success/skip."""
    if not action:
        print("==> pre-benchmark: (none configured; using running server)", flush=True)
        return True
    resolved = _resolve_command(action["command"], model)
    cwd = action.get("cwd") or default_cwd
    shell = isinstance(resolved, str)
    printable = resolved if shell else " ".join(resolved)
    print(f"==> pre-benchmark: {printable} (cwd={cwd})", flush=True)
    if dry_run:
        return True
    rc = subprocess.run(resolved, cwd=cwd, shell=shell).returncode  # nosec B602 # trusted executable YAML; shell strings are supported
    if rc != 0:
        print(f"    pre-benchmark action failed (rc={rc})", file=sys.stderr)
        return False
    return True


def run_benchmark(cfg, model, dry_run):
    paths = cfg["paths"]
    bench_dir = paths["benchmark_dir"]
    out_dir = os.path.join(bench_dir, paths["output_root"], model["id"])
    results_json = os.path.join(out_dir, "results.json")
    report_md = os.path.join(out_dir, "report.md")

    env = dict(os.environ)
    env.update(cfg["bench_env"])
    env["BENCH_BASE_URL"] = model["base_url"]
    env["BENCH_MODEL"] = model["bench_model"]
    env["BENCH_RESULTS_JSON"] = results_json
    env["BENCH_REPORT_MD"] = report_md

    cmd = [paths["python"], "-m", "bench.run_all"]
    print(f"==> benchmark: BENCH_MODEL={model['bench_model']} "
          f"BENCH_BASE_URL={model['base_url']} -> {out_dir}", flush=True)
    if dry_run:
        print(f"    (dry-run) {' '.join(cmd)} (cwd={bench_dir})")
        return None
    os.makedirs(out_dir, exist_ok=True)
    rc = subprocess.run(cmd, cwd=bench_dir, env=env).returncode  # nosec B603 # operator-selected Python interpreter; no shell
    if rc != 0:
        print(f"    bench.run_all failed (rc={rc})", file=sys.stderr)
        return None
    return results_json


def _summarize(results_json):
    try:
        with open(results_json) as fh:
            data = json.load(fh)
        return data.get("status", "?"), data.get("output_tps_avg")
    except (OSError, json.JSONDecodeError):
        return "no results.json", None


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", required=True, help="Path to the sweep YAML.")
    ap.add_argument("--only", default=None,
                    help="Comma-separated model ids to run (subset).")
    ap.add_argument("--dry-run", action="store_true",
                    help="Print planned commands without running the action or benchmark.")
    ap.add_argument("--continue-on-error", action="store_true",
                    help="Keep going after a model fails (default: stop).")
    args = ap.parse_args()

    cfg = load_config(args.config)
    models = cfg["models"]
    if args.only:
        wanted = {s.strip() for s in args.only.split(",") if s.strip()}
        unknown = wanted - {m["id"] for m in models}
        if unknown:
            _die(f"--only ids not in config: {', '.join(sorted(unknown))}")
        models = [m for m in models if m["id"] in wanted]

    wait = cfg["wait"]
    # Where a command with no explicit cwd runs: benchmark_dir is always valid.
    default_cwd = cfg["paths"]["benchmark_dir"]
    summary = []  # (id, result_line)
    for m in models:
        print(f"\n{'=' * 70}\n[{m['id']}] model={m['bench_model']} "
              f"base_url={m['base_url']}\n{'=' * 70}", flush=True)

        if not run_action(m["_action"], m, default_cwd, args.dry_run):
            summary.append((m["id"], "pre-benchmark action failed"))
            if args.continue_on_error:
                continue
            _sweep_done(summary)
            sys.exit(1)

        if not args.dry_run:
            ready = wait_until_ready(
                m["base_url"], m["bench_model"],
                wait["ready_timeout_sec"], wait["poll_interval_sec"])
            if not ready:
                summary.append((m["id"], "not ready (timeout)"))
                if args.continue_on_error:
                    continue
                _sweep_done(summary)
                sys.exit(1)

        results_json = run_benchmark(cfg, m, args.dry_run)
        if args.dry_run:
            summary.append((m["id"], "dry-run"))
            continue
        if results_json is None:
            summary.append((m["id"], "benchmark failed"))
            if args.continue_on_error:
                continue
            _sweep_done(summary)
            sys.exit(1)

        status, tps = _summarize(results_json)
        summary.append((m["id"], f"status={status} avg_tok/s={tps}"))

    _sweep_done(summary)
    failed = any(any(w in line for w in ("failed", "not ready", "no results"))
                 for _, line in summary)
    sys.exit(1 if failed else 0)


def _sweep_done(summary):
    print(f"\n{'=' * 70}\nSweep summary\n{'=' * 70}")
    width = max((len(i) for i, _ in summary), default=4)
    for mid, line in summary:
        print(f"  {mid.ljust(width)}  {line}")


if __name__ == "__main__":
    main()
