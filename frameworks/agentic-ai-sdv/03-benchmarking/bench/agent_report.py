# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Render agent E2E benchmark Markdown report."""
import statistics
from collections import defaultdict


def _v(x, unit="", dash="—"):
    if x is None:
        return dash
    if isinstance(x, float):
        return f"{x:.2f}{unit}"
    return f"{x}{unit}"


def _percentile(values, p):
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    values = sorted(values)
    k = (len(values) - 1) * (p / 100.0)
    f = int(k)
    c = min(f + 1, len(values) - 1)
    if f == c:
        return values[f]
    return values[f] + (values[c] - values[f]) * (k - f)


def _group_by_scenario(runs):
    """Group runs by scenario id, preserving first-seen order."""
    grouped = {}
    for r in runs:
        grouped.setdefault(r.get("scenario"), []).append(r)
    return grouped


def _summarize_runs(runs):
    by_key = defaultdict(list)
    for r in runs:
        if not r.get("ok"):
            continue
        e2e = r.get("e2e_ms")
        if e2e is None:
            continue
        sid = r["scenario"]
        cell = r.get("cell") or {}
        key = (sid, tuple(sorted(cell.items())))
        by_key[key].append(e2e)

    summary = {}
    for (sid, cell_items), values in by_key.items():
        cell = dict(cell_items)
        entry = {
            "n": len(values),
            "e2e_median_ms": round(statistics.median(values), 2),
            "e2e_mean_ms": round(statistics.mean(values), 2),
            "e2e_p95_ms": round(_percentile(values, 95) or 0, 2),
        }
        summary.setdefault(sid, []).append({"cell": cell, **entry})
    return summary


def _md_quote(text: str) -> list[str]:
    return [f"> {line}" if line else ">" for line in text.splitlines()]


def build_report(res: dict) -> str:
    lines = []
    status = res.get("status", "unknown")
    gw = res.get("gateway_url", "n/a")
    lines.append("# Agent E2E Benchmark Report\n")
    lines.append(f"_Generated: {res.get('generated_at', 'n/a')}_\n")
    lines.append("## Summary\n")
    lines.append(f"- **Status:** {status}")
    lines.append(f"- **Gateway:** {gw}")

    pre = res.get("preflight") or {}
    lines.append(f"- **Gateway health:** {_v(pre.get('health_ok'))} — {pre.get('health_detail', '')}")
    if pre.get("models_ok"):
        models = pre.get("models") or []
        lines.append(f"- **Models:** {', '.join(models) if models else '—'}")
    elif pre.get("models_detail"):
        lines.append(f"- **Models check:** {pre.get('models_detail')}")

    runs = res.get("matrix_runs") or []
    ok_count = sum(1 for r in runs if r.get("ok"))
    lines.append(f"- **Runs:** {ok_count}/{len(runs)} succeeded\n")

    if runs:
        lines.append("## Results by case\n")
        lines.append("| Scenario | Status | Time taken |")
        lines.append("|---|---|---|")
        for sid, sruns in _group_by_scenario(runs).items():
            passed = all(r.get("ok") for r in sruns)
            times = [r.get("e2e_ms") for r in sruns if r.get("e2e_ms") is not None]
            median_ms = statistics.median(times) if times else None
            time_s = median_ms / 1000.0 if median_ms is not None else None
            lines.append(f"| {sid} | {'Pass' if passed else 'Failed'} | {_v(time_s, 's')} |")
        lines.append("")
        lines.append(
            "> Status = execution success (agent responded within timeout, no error); "
            "output correctness is by manual review. Time taken is the median E2E "
            "latency across a scenario's runs.\n"
        )

    art_root = res.get("response_artifacts_dir")
    if art_root:
        lines.append("## Response artifacts (manual review)\n")
        lines.append(
            f"Assistant and prompt text for each matrix run are under "
            f"`{art_root}/` (not auto-scored). "
            f"Pair `*.prompt.txt` with `*.assistant.txt`.\n"
        )
        lines.append("| Scenario | Rep | Assistant file |")
        lines.append("|---|---|---|")
        for r in runs:
            path = r.get("response_artifact") or "—"
            lines.append(
                f"| {r.get('scenario')} | {r.get('rep')} | `{path}` |"
            )
        lines.append("")

    previews = [
        r for r in runs
        if r.get("ok") and r.get("scenario") == "task_video_analysis" and r.get("response_preview")
    ]
    if previews:
        lines.append("## Video analysis result\n")
        for r in previews:
            cell = r.get("cell") or {}
            cell_s = ", ".join(f"{k}={v}" for k, v in sorted(cell.items())) or "default"
            lines.append(f"### {r.get('scenario')} rep {r.get('rep')} ({cell_s})\n")
            lines.extend(_md_quote(r["response_preview"]))
            lines.append("")

    if status == "gateway_unavailable":
        lines.append(
            "> Hermes gateway was unreachable; matrix was not executed. "
            "Use `--dry-run` to validate config while the gateway is down.\n"
        )

    summary = res.get("summary") or _summarize_runs(runs)
    if summary:
        lines.append("## E2E latency by scenario\n")
        for sid, cells in summary.items():
            lines.append(f"### {sid}\n")
            lines.append("| Cell | N | Median (ms) | Mean (ms) | P95 (ms) |")
            lines.append("|---|---|---|---|---|")
            for c in cells:
                cell = c.get("cell") or {}
                cell_s = ", ".join(f"{k}={v}" for k, v in sorted(cell.items())) or "default"
                lines.append(
                    f"| {cell_s} | {c.get('n')} | {_v(c.get('e2e_median_ms'))} | "
                    f"{_v(c.get('e2e_mean_ms'))} | {_v(c.get('e2e_p95_ms'))} |"
                )
            lines.append("")

    if runs:
        lines.append("## Run log\n")
        lines.append("| Scenario | Rep | Cell | OK | E2E (ms) | First content (ms) | Tool results | Error |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for r in runs:
            cell = r.get("cell") or {}
            cell_s = ", ".join(f"{k}={v}" for k, v in sorted(cell.items())) or "—"
            err = (r.get("error") or "")[:60].replace("|", "/")
            lines.append(
                f"| {r.get('scenario')} | {r.get('rep')} | {cell_s} | {r.get('ok')} | "
                f"{_v(r.get('e2e_ms'))} | {_v(r.get('first_content_ms'))} | "
                f"{_v(r.get('tool_results'))} | {err or '—'} |"
            )
        lines.append("")

    return "\n".join(lines)


def attach_summary(res: dict) -> dict:
    res["summary"] = _summarize_runs(res.get("matrix_runs") or [])
    return res
