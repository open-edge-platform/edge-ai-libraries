# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Throughput scaling under concurrency (§6)."""
import time
import asyncio
import statistics

from . import config, client, prompts
from .latency import _pct


async def _run_level(session, concurrency, n_requests, prompt):
    """Run n_requests through the server with a bounded concurrency, using a
    worker-pool so exactly `concurrency` requests are in flight at once."""
    config.dbg(f"throughput._run_level ENTER concurrency={concurrency} "
               f"n_requests={n_requests} max_tokens={config.THROUGHPUT_MAX_TOKENS}")
    sem = asyncio.Semaphore(concurrency)
    results = []

    async def one():
        async with sem:
            return await client.stream_completion(
                session, prompt, max_tokens=config.THROUGHPUT_MAX_TOKENS)

    wall_start = time.perf_counter()
    tasks = [asyncio.create_task(one()) for _ in range(n_requests)]
    done = 0
    for t in asyncio.as_completed(tasks):
        results.append(await t)
        done += 1
        if done == 1 or done % 5 == 0 or done == n_requests:
            config.dbg(f"throughput._run_level concurrency={concurrency} "
                       f"completed {done}/{n_requests}")
    wall = time.perf_counter() - wall_start
    config.dbg(f"throughput._run_level EXIT concurrency={concurrency} "
               f"wall={wall:.2f}s")

    ok = [r for r in results if r.ok]
    failed = len(results) - len(ok)
    total_tokens = sum(r.output_tokens for r in ok)
    latencies = [r.e2e_ms for r in ok if r.e2e_ms is not None]

    return {
        "concurrency": concurrency,
        "requests": n_requests,
        "success": len(ok),
        "failed": failed,
        "error_rate": round(failed / n_requests, 4) if n_requests else None,
        "wall_sec": round(wall, 3),
        "requests_per_sec": round(len(ok) / wall, 3) if wall > 0 else None,
        "tokens_per_sec": round(total_tokens / wall, 2) if wall > 0 else None,
        "avg_latency_ms": round(statistics.mean(latencies), 1) if latencies else None,
        "p95_latency_ms": round(_pct(latencies, 95), 1) if latencies else None,
    }


async def run_sweep(session, sampler=None):
    """Run every concurrency level; return list of per-level metrics."""
    prompt = prompts.get_prompt("medium")
    levels = []
    total = len(config.CONCURRENCY_LEVELS)
    config.dbg(f"throughput.run_sweep ENTER levels={config.CONCURRENCY_LEVELS}")
    for idx, c in enumerate(config.CONCURRENCY_LEVELS, 1):
        # at least one full batch per level; scale requests with concurrency
        n = max(config.REQUESTS_PER_LEVEL, c)
        print(f"    [sweep {idx}/{total}] concurrency={c} requests={n} ...",
              flush=True)
        config.dbg(f"throughput.run_sweep START level {idx}/{total} concurrency={c}")
        t0 = sampler.mark() if sampler else None
        res = await _run_level(session, c, n, prompt)
        t1 = sampler.mark() if sampler else None
        if sampler:
            res["resources"] = sampler.window(t0, t1)
        levels.append(res)
        print(f"    [sweep {idx}/{total}] concurrency={c} DONE "
              f"tok/s={res.get('tokens_per_sec')} "
              f"err_rate={res.get('error_rate')}", flush=True)
        config.dbg(f"throughput.run_sweep END level {idx}/{total} concurrency={c} "
                   f"tok/s={res.get('tokens_per_sec')}")
        # Cooldown between levels so the GPU driver settles (skip after last).
        cd = getattr(config, "THROUGHPUT_LEVEL_COOLDOWN_SEC", 0)
        if cd and idx < total:
            config.dbg(f"throughput.run_sweep cooldown {cd}s before next level")
            await asyncio.sleep(cd)
    config.dbg("throughput.run_sweep EXIT")
    return levels
