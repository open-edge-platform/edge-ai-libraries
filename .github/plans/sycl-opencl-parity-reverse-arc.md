# SYCL catch-up vs optimized OpenCL on Intel Arc

Reverse of [opencl-sycl-extract-parity-arc.md](opencl-sycl-extract-parity-arc.md).
OpenCL on the CudaSift path is now competitive on ladder **Total** (and much
faster on 1080p match). This plan asks why SYCL is behind where it loses, and
whether SYCL can close that gap **without quality loss vs the current OpenCL
baseline**.

Scope: `libraries/sift-extractor` on `sift-sycl-opencl-perf-parity`. Lab host
`labrat@10.91.86.21`. Prefer host proxy and `sift-ssh-control`.

## Measured starting point (SoR evidence)

Final OpenCL-keeper ladder (`phaseC2`, warmup 10 / runs 20, `img1.png`):

| Size | Extract O/S | Match O/S | Total O/S | Total Δ (O vs S) |
| --- | ---: | ---: | ---: | ---: |
| VGA | 2.54 / 2.29 | 2.60 / 2.24 | 5.15 / 4.82 | OpenCL +6.8% |
| SXGA | 5.24 / 3.95 | 5.40 / 4.99 | 10.65 / 9.74 | OpenCL +9.3% |
| 1080p | 7.40 / 5.63 | 7.49 / 12.92 | 14.89 / 19.78 | OpenCL **−24.7%** |

Split:

- **Extract:** SYCL still ahead at all three sizes (~11–33%).
- **Match:** OpenCL wins hard at 1080p (~42% faster). VGA/SXGA match is close
  (OpenCL slightly slower).
- **Total:** OpenCL within 10% slower at VGA/SXGA; clearly faster at 1080p via
  match.

Quality corpus (CudaSift knobs, after host-coordinate fix `671524e9`): OpenCL
and SYCL inlier fractions track closely on most warps; illumination remains the
largest gap. Treat that corpus as the **quality floor** for SYCL changes.

## Goal (SoR)

##### SYCL Total within 10% of OpenCL (SoR)

On Arc, ladder **Total** for **VGA**, **SXGA**, and **1080p** must each satisfy
`Total_SYCL ≤ 1.10 × Total_OpenCL` against the **frozen OpenCL keeper binary**
(or newer OpenCL if both move together). SYCL faster than OpenCL satisfies the
SoR.

Primary controlled variable when Total misses: **SYCL match ms** at 1080p (and
any match regression at VGA/SXGA). Do not slow OpenCL to pass.

##### Quality non-regression (SoR)

SYCL must not lose geometric quality vs the OpenCL baseline on the frozen
`validate_sift_pair` / corpus protocol (ladder-matched knobs: intervals=5,
contrast=3, initBlur=1):

- No profile with OpenCL inlier fraction ≥ 0.5 may drop SYCL pooled inlier
  fraction by more than **0.05 absolute** vs the pre-change SYCL row, **and**
- SYCL pooled inlier fraction must stay within **0.08 absolute** of OpenCL on
  identity / rotation30 / combined (the profiles used as ship gates).

Cite [Quality non-regression (SoR)](#quality-non-regression-sor) from experiment
logs; do not restate thresholds elsewhere.

## Stop conditions

### Success

All three sizes meet [SYCL Total within 10% of OpenCL (SoR)](#sycl-total-within-10-of-opencl-sor)
and [Quality non-regression (SoR)](#quality-non-regression-sor). Commit keepers;
update this plan’s execution result.

### Hard stop

1. **Match lower bound.** After ≥ 3 distinct SYCL match shapes aimed at
   OpenCL-like residency / tiling / launch count, 1080p SYCL match device or
   wall time stays ≥ 0.9× the pre-change SYCL match (no ≥10% cut), while OpenCL
   match remains ≥20% faster.
2. **Quality break.** Any keeper candidate fails Quality non-regression;
   revert; count as failed experiment.
3. **Budget.** ≤ **8** scored Arc experiments (build + ladder, or build +
   quality corpus), then write `SYCL_GAP.md`.

## Measurement contract

Every scored experiment:

1. Rsync SYCL (and only needed OpenCL) sources; rebuild `resolution_ladder_bench`
   and, when quality is in scope, `validate_sift_pair`.
2. Ladder: warmup ≥ 10, runs ≥ 20; report extract / match / Total for O and S.
3. When touching match or descriptor layout: run quality-export identity +
   rotation30 + combined (ladder-matched config) before declaring a keep.
4. Log one row: id, hypothesis, VGA/SXGA/1080 Tot% (S vs O), match ms S/O,
   quality gate, keep/revert.
5. Revert on Total or quality regression vs current best SYCL. Do not commit the
   STAR patch.

## Experiment log template

```text
| id | hypothesis | VGA S/O Tot% | SXGA | 1080 | match 1080 S/O | quality | keep/revert |
```

---

## Phase A — Attribute the SYCL deficit

**Hypothesis:** 1080p Total loss is almost entirely match; extract is not the
problem for the reverse SoR.

- Break SYCL match wall into setup / upload / kernel / readback (or existing
  timers if present). Compare to OpenCL `match_last_self` residency (no host
  descriptor re-upload).
- Confirm feature counts and descriptor residency differ (OpenCL keeps extract
  descriptors on-device uncapped).

**Pass:** Written split: SYCL match overhead categories with ms.  
**Counts as** setup + optional short ladder.

---

## Phase B — SYCL match residency and launch shape (≤ 3 experiments)

Align SYCL match with OpenCL’s resident advantages without changing geometry
scoring semantics.

| Id | Axis | Approach |
| --- | --- | --- |
| B1 | No re-upload | Keep extract descriptors in device USM / buffers for self-match; skip host round-trip on ladder path |
| B2 | Kernel shape | Match OpenCL tiled matcher work division / tile sizes where SYCL is launch- or bandwidth-bound |
| B3 | Fewer syncs | Remove redundant queue waits / host staging on MatchSiftData ladder path |

**Keep if:** 1080p SYCL match ↓ ≥ 15% and Quality non-regression passes.  
**After B:** if SoR met → stop success. Else Phase C only if extract becomes
binding for VGA/SXGA Total vs OpenCL.

---

## Phase C — SYCL extract (only if still needed)

Do **not** chase extract while SYCL extract remains ahead of OpenCL. Enter C
only if, after match work, VGA or SXGA Total still miss the SoR **and** extract
is the larger term in the remaining gap.

Possible axes (pick ≤ 2): host handoff, orientation/descriptor launch batching,
FindPoints occupancy—each with quality gate.

---

## Phase D — Decision package

If SoR unmet, write
`~/SIFT/results/<date>/sycl-opencl-parity-arc/SYCL_GAP.md` (mirror under
`.github/plans/`):

1. Measured extract / match / Total S vs O.
2. Match work-volume and residency comparison to OpenCL.
3. Experiment log.
4. Verdict: SYCL match cannot reach OpenCL residency on this stack, or still
   open via runtime/compiler work outside the repo.
5. Recommendation: keep dual backends with OpenCL default on Arc for Total, or
   continue outside this budget.

---

## Autonomy rules

1. One experiment at a time; commit SYCL keepers only; never leave Arc on a
   regressing SYCL binary.
2. OpenCL keeper path is the performance and quality reference; do not weaken
   OpenCL to make SYCL look better.
3. Prefer host env proxy and existing SSH multiplex.
4. Rejected: changing ratio/inlier thresholds to pass quality; accepting
   feature-count-only “quality.”

## Execution order

```text
A (attribute match vs extract)
  → B1 → B2 → [B3] → ladder + quality gate
  → if SoR met: STOP success
  → else if extract binds Total: C (≤2)
  → else D (SYCL_GAP.md) → STOP
```

## Current references

- OpenCL keepers: `bcf5720c`, `ef4eaf3e`, `671524e9` (and plan
  [EXTRACT_GAP-opencl-sycl-extract-parity-arc.md](EXTRACT_GAP-opencl-sycl-extract-parity-arc.md)).
- Quality method: `docs/comparison.md` → `validate_sift_pair` quality-export /
  corpus; ladder-matched config `nOctaveLayers=5`, contrasts=3.
- Staging: `~/.local/share/sift-extractor-staging/arc-perf-parity-cudasift-20260321`.

## Execution result (2026-03-22)

**SoR not met.** Hard stop: match lower bound.

1080p SYCL match stayed ~13.2 ms across SoA residency, tile 16/32/64, and
host slim/none; OpenCL match ~7.5–7.7 ms. Extract was not binding (SYCL still
leads extract at 1080p). After n² normalization for feature count, ~1.5×
kernel/runtime tax remains on the SYCL OpenCL backend.

No SYCL match keeper landed; default remains AoS `MatchSiftData`. Decision
package: [SYCL_GAP-sycl-opencl-parity-reverse-arc.md](SYCL_GAP-sycl-opencl-parity-reverse-arc.md)
and `~/SIFT/results/20260322/sycl-opencl-parity-arc/SYCL_GAP.md`.

Follow-ups outside this budget: OpenCL-interop CLC match from the SYCL path,
or repair Level Zero (`zelLoaderTracingLayerInit` segfault on labrat).
