# OpenCL↔SYCL extract parity on Intel Arc

Autonomous agent plan for OpenCL SIFT extract performance against the SYCL
CudaSift reference on Intel Arc. Scope is `libraries/sift-extractor` on branch
`sift-sycl-opencl-perf-parity`.

## Goal (SoR)

##### Ladder Total within 10% (SoR)

On Arc (`labrat@10.91.86.21`), ladder **Total** (upload + extract + match) for
**VGA**, **SXGA**, and **1080p** must each be **no more than 10% slower** than
SYCL (`Total_OpenCL ≤ 1.10 × Total_SYCL`). OpenCL faster than SYCL satisfies
the SoR.

Evidence: `resolution_ladder_bench` medians (warmup ≥ 10, runs ≥ 20), fixture
`img1.png`, OpenCL `cudasift_scale_space` + `materialize_descriptors=false`,
SYCL contrast = 3 / initBlur = 1. Artifacts under `~/SIFT/results/…`.

If 1080p Total already clears the SoR while VGA/SXGA miss, treat **extract ms**
as the controlled variable (match already favors OpenCL at 1080p).

## Baseline

Committed best at plan authoring (`69dbacd4` lineage):

| Resolution | Total vs SYCL | Extract (OCL / SYCL) |
| --- | ---: | ---: |
| VGA | ~+45% | ~4.4 / 2.3 ms |
| SXGA | ~+36% | ~7.8 / 4.0 ms |
| 1080p | ~−8% | ~10.3 / 5.6 ms |

OpenCL warm extract is dominated by extrema wall (~50–60%) and descriptors
(~25–40%). Gauss/DoG is near parity. The remaining gap is algorithm/kernel
shape (dense DoG extrema vs SYCL tiled FindPoints; gradient-plane ori/desc vs
SYCL bilinear LowPass sampling). It is not host↔device DMA on the resident
ladder path.

## Stop conditions

### Success

All three resolutions satisfy [Ladder Total within 10% (SoR)](#ladder-total-within-10-sor)
on a clean ladder run. Save artifacts; commit the winning slice.

### Hard stop — progress not possible

Emit a concrete analysis package when any of the following holds:

1. **FindPoints lower bound.** Extrema device time stays worse than dense fused
   after ≥ 3 distinct FindPoints shapes that each target SYCL-like work volume
   (tile early-out / fewer WIs), and none beats dense fused extrema device_ms by
   ≥ 10%.
2. **Ori/desc saturated.** After Phase B, ori+desc device time is within ~15% of
   SYCL-equivalent cost, yet VGA/SXGA Total still miss the SoR by a margin that
   only extrema could close — and Phase C has failed the FindPoints gate.
3. **Quality break.** Feature counts drift > ~15% from SYCL, or match Total
   regresses > 10%, while chasing extract. Reject that branch; count as a failed
   experiment.
4. **Budget.** ≤ **8** scored Arc experiments (build + ladder), or ~**2** focused
   agent-days, whichever comes first — then write the failure analysis.

## Measurement contract

Every scored experiment:

1. Rsync touched sources to Arc staging; rebuild `resolution_ladder_bench`.
2. Warm profile (`SIFT_OPENCL_PROFILE=1`, short run): gauss / extrema_refine /
   ori / desc; batch `device_ms` when present; **extrema kernel device_ms** once
   Phase A lands.
3. Ladder (warmup 10 / runs 20): VGA, SXGA, 1080p Total % vs SYCL and extract ms.
4. Append one log row: id, hypothesis, kernel shape, feats, extract, Total%,
   extrema_ms, desc_device_ms, keep/revert.
5. **Revert** on regression vs current best. Prefer host proxy and existing SSH
   control path. Do not commit the STAR patch or unrelated files.

## Experiment log template

```text
| id | hypothesis | shape | VGA Tot% | SXGA Tot% | 1080 Tot% | extrema_dev_ms | desc_dev_ms | keep/revert |
```

---

## Phase A — Instrumentation

**Hypothesis:** Wall `extrema_refine_ms` mixes kernel + host; FindPoints work
needs kernel-only device_ms.

- Retain detect events; print `clGetEventProfilingInfo` for fused FindPoints /
  detect even when other stages are unprofiled.
- Optional: SYCL stage timers side-by-side if already available.

**Pass:** Dense fused VGA extrema **device_ms** known vs wall.  
**Fail / skip risk:** Do not burn Phase C blind.

Counts as **1** scored experiment if a ladder is also run; otherwise setup-only.

---

## Phase B — Orientation and descriptor shape (2–3 experiments)

Medium difficulty; predictable extract reduction before FindPoints bets.

| Id | Change | Keep if |
| --- | --- | --- |
| B1 | SYCL-like orientations: bilinear samples from LowPass, ~121-thread WG per point; bypass full mag/ori plane on cudasift path | ori device_ms ↓ ≥ 30%; feature counts stable |
| B2 | SYCL-like descriptors: 16×8 WG, bilinear from LowPass, local histogram; skip precomputed gradients when B1 works | desc device_ms ↓ ≥ 30%; ladder Total improves |
| B3 | Pitch-align LowPass/DoG `align(w, 128)` if B1/B2 need coalescing | no quality break |

After B: if SoR met → **stop success**. If VGA Total still > +15% → Phase C.

---

## Phase C — FindPoints shape search (≤ 3 scored variants)

Do **not** re-run failed ports: literal SYCL barrier-heavy FindPoints, in-WG abs
early-out on dense 3D launch, hot-tile prefilter with blocking count read.

Each variant changes **one** structural axis:

| Id | Axis | Approach |
| --- | --- | --- |
| C1 | Fewer barriers | Tile early-out with subgroup reduce (or one barrier); MEMWID WG; pitched DoG |
| C2 | Two kernels, async | Mark hot tiles → non-blocking compact → find on hot list; overlap mark of octave *N+1* with find of *N* |
| C3 | CudaSift dataflow | Atomic append to persistent SiftPoint-like buffer; one-shot refine; skip OpenCL record/concat on cudasift path |

**Per-variant gate:** If extrema **device_ms** is not ≤ 0.9× dense fused, revert
immediately (no ladder polish on a slower kernel).

**Success:** Extrema device_ms in SYCL ballpark (~1 ms VGA-scale) and SoR met.  
**FindPoints failure evidence:** C1–C3 all fail the 0.9× gate, or pass device_ms
but cannot hold feature/match quality.

---

## Phase D — Decision package (if SoR unmet)

Write `~/SIFT/results/<date>/opencl-perf-parity-arc/EXTRACT_GAP.md` (and
optionally mirror under this plans tree) containing:

1. **Measured split** — SYCL vs OpenCL extract ms; OpenCL gauss / extrema_device /
   ori_device / desc_device.
2. **Work volume** — WI counts / bytes for best OpenCL FindPoints vs SYCL
   FindPoints.
3. **Experiment log** — Phases A–C with keep/revert.
4. **Verdict**
   - *OpenCL-on-Arc cannot match SYCL extract* if FindPoints work volume is
     SYCL-like but device_ms stays much larger, **or** only dense fused wins and
     its lower bound still leaves Total outside the SoR after Phase B.
   - *Still possible outside this OpenCL stack* if the same algorithm wins under
     SYCL/DPC++ but loses under OpenCL (compiler/runtime), documented by C
     variants.
5. **Recommendation** — stop; use SYCL for extract; or pursue Intel OpenCL
   occupancy/compiler work outside this repo.

---

## Autonomy rules

1. One experiment at a time; commit **keepers** only; never leave Arc on a
   regressing binary.
2. Prefer host environment proxy; existing `sift-ssh-control` SSH multiplex.
3. Do not widen quality scope beyond ladder feature ±15% / match sanity.
4. After each keep, update “current best” in the experiment log.
5. Rejected shapes (do not retry as-is): literal SYCL FindPoints port; dense 3D
   local abs early-out; blocking hot-tile prefilter.

## Execution order

```text
A (instrument)
  → B1 → B2 → [B3 if needed] → ladder check
  → if SoR met: STOP success
  → else C1 → C2 → C3 (profile gate → ladder → revert/keep)
  → if SoR met: STOP success
  → else D (EXTRACT_GAP.md) → STOP
```

## Current best reference

- Branch: `sift-sycl-opencl-perf-parity`
- Recent keepers: fused find+refine; skip unique hash; thin host dispatch;
  256-wide dense WGs; descriptor event wait (no `clFinish`); direct record write
  from fused detect (`69dbacd4`).
- Staging: `~/.local/share/sift-extractor-staging/arc-perf-parity-cudasift-20260321`
  on Arc.

---

## Execution result (2026-03-21)

SoR **met** under one-sided reading (OpenCL ≤10% slower; faster is fine):
VGA +6.8%, SXGA +9.3%, 1080p −24.7%.

Keepers: `bcf5720c`, `ef4eaf3e`. Write-up:
[EXTRACT_GAP-opencl-sycl-extract-parity-arc.md](EXTRACT_GAP-opencl-sycl-extract-parity-arc.md)
and `~/SIFT/results/20260321/opencl-perf-parity-arc/EXTRACT_GAP.md`.
