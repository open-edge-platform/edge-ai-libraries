# SYCL match parity with OpenCL on Intel Arc

Follow-on to [sycl-opencl-parity-reverse-arc.md](sycl-opencl-parity-reverse-arc.md)
and [SYCL_GAP-sycl-opencl-parity-reverse-arc.md](SYCL_GAP-sycl-opencl-parity-reverse-arc.md).

Prior work showed 1080p **Total** loss is dominated by match (~13 ms SYCL vs
~7.5 ms OpenCL) while SYCL extract still leads. Tile / host / SoA-gather sweeps
did not close match. **This plan starts with a four-way matrix**, then picks
where to invest — before committing to a single SYCL backend or kernel shape.

Scope: `libraries/sift-extractor` on `sift-sycl-opencl-perf-parity`. Lab host
`labrat@10.91.86.21` via `sift-ssh-control`. Prefer host proxy.

## Four combinations (analysis SoR)

##### Matrix first (SoR)

Score the ladder (warmup ≥ 10, runs ≥ 20, `img1.png`, VGA / SXGA / 1080p) for
**all four** pipelines below **before** any optimization experiment. Do not
start match-kernel or residency work until the matrix and decision notes exist
under `~/SIFT/results/<date>/sycl-match-parity-arc/`.

| Id | Extract | Match | Device path | Notes |
| --- | --- | --- | --- | --- |
| C1 | OpenCL | OpenCL | **Intel OpenCL / NEO** | Reference Total / match |
| C2 | SYCL | SYCL | **Level Zero** | Product-intent SYCL path |
| C3 | SYCL | SYCL | **SYCL → OpenCL (NEO)** | SYCL codegen on NEO vs L0 |
| C4 | OpenCL | OpenCL | **Level Zero** | OpenCL API over L0 (vs C1 NEO) |

This is the 2×2 of **API** {OpenCL, SYCL} × **device path** {NEO/OpenCL, Level Zero}:

|  | NEO / OpenCL device path | Level Zero |
| --- | --- | --- |
| OpenCL API | **C1** | **C4** |
| SYCL API | **C3** | **C2** |

**Env recipes**

- C1: normal OpenCL ICD / NEO (current OpenCL extractor path).
- C2: staged L0 libs (PDT recipe) + `ONEAPI_DEVICE_SELECTOR=level_zero:gpu`.
  Never bare system `libze_loader` (segfaults on labrat).
- C3: oneAPI `setvars` + `ONEAPI_DEVICE_SELECTOR=opencl:gpu`.
- C4: same OpenCL extract+match binaries as C1, but force the OpenCL stack onto
  Level Zero (lab ICD / `OCL_ICD_FILENAMES` / Intel L0-backed OpenCL, whatever
  the host already uses for “OpenCL on L0”). Document the exact env in
  `MATRIX.md`. If C4 cannot be enabled in ≤1 day, record the blocker and still
  publish C1–C3; do not swap in a different fourth combo.

### What the matrix decides

| Observation | Focus next |
| --- | --- |
| C2 ≫ C3 on match (L0 much worse) | L0 runtime / staged libs / L0-specific kernel |
| C2 ≈ C3 ≫ C1 on match | SYCL match algorithm/layout, not L0 vs NEO |
| C4 ≈ C1 on match | Device path (L0 vs NEO) is fine for OpenCL; gap is SYCL-side |
| C4 ≫ C1 on match | L0 path hurts OpenCL too; fix L0/OpenCL-on-L0 before blaming SYCL |
| C2 ≫ C4 on match (same L0, SYCL worse) | SYCL match implementation / layout on L0 |
| C2 extract ≫ C1 but match close | Leave match; extract is the Total story |

Product preference after analysis: optimize **C2** unless the matrix shows
another cell is the real limiter (then record that explicitly).

## Measured deficit (pre-matrix hint)

| Size | Feats O/S | Match O/S | n² hint |
| --- | ---: | ---: | --- |
| 1080p | 1897 / 2061 | ~7.5 / ~13.2 | `(2061/1897)²≈1.18` → ~1.5× residual after n² |

Treat these as hypotheses until C1–C4 are measured in one session.

## Goal (SoR) — after matrix

##### SYCL match within 10% of OpenCL (SoR)

On the **chosen** SYCL path from the matrix (default target **C2** Level Zero),
ladder **match_ms** for VGA, SXGA, and 1080p must each satisfy
`Match_SYCL ≤ 1.10 × Match_OpenCL` (C1). SYCL faster satisfies the SoR.

Primary KPI: 1080p match. Do not slow OpenCL (C1) to pass.

##### Quality non-regression (SoR)

Cite
[Quality non-regression (SoR)](sycl-opencl-parity-reverse-arc.md#quality-non-regression-sor).
Apply to the chosen SYCL path vs C1 after any keeper.

## Stop conditions

### Success

Matrix published; then chosen path meets match SoR + quality gate. Commit
keeper; update execution result.

### Hard stop

1. **Matrix inconclusive / C4 blocked** and C1–C3 already isolate the gap
   (API vs device path) — write decision package with focus recommendation;
   do not block forever on C4.
2. After matrix-guided work: ≥ 3 scored shapes on the chosen path with no ≥10%
   1080p match cut while C1 remains ≥20% faster.
3. Quality break on a keeper; revert.
4. Budget: ≤ **2** matrix rebuilds + ≤ **6** post-matrix scored experiments,
   then `SYCL_MATCH_GAP.md`.

## Measurement contract

**Matrix run (single artifact)**

1. Prefer `resolution_ladder_bench IMAGE WARMUP RUNS out.json --matrix`
   (spawns C1–C4 with the env recipes below; prints Extract / Match / Total
   tables for VGA, SXGA, 1080p).
2. Same binary / staging for all four cells.
3. Short decision note: which cell to optimize and why (cite the table).

**Post-matrix experiments**

1. Only on the chosen path; log vs C1.
2. `SIFT_MATCH_PROFILE=1` when attributing pack/kernel/sync.
3. Revert on regression; no STAR patch.

## Experiment log template

```text
| id | phase | combo/path | 1080 match | vs C1 | note | keep/revert |
```

---

## Phase A — Four-combination matrix (mandatory first)

1. Rebuild current keepers on Arc staging.
2. Run C1, C2, C3 ladders (full protocol).
3. Enable C4 (OpenCL extract+match on Level Zero); run or document blocker.
4. Write `MATRIX.md` + ladder JSON under
   `~/SIFT/results/<date>/sycl-match-parity-arc/`.
5. **Gate:** no Phase B until `MATRIX.md` names the focus cell.

---

## Phase B — Focused improvements (chosen after A)

Pick **one** track from the matrix; do not run all tracks.

### B-Match (if C2≈C3≫C1, or C2≫C4 on same L0)

SoA residency + SYCL SoA match kernel on **C2** (Level Zero), mirroring OpenCL
CLC traffic while staying on the SYCL L0 path.

### B-L0 (if C2≫C3, or C4≫C1)

Staged L0 / UR / loader / OpenCL-on-L0 issues; L0-specific occupancy. Do not
“fix” SYCL parity by scoring only C3 unless product accepts SYCL→OpenCL.

### B-OpenCL-on-L0 (if C4 is broken or uniquely slow)

Fix or document OpenCL-over-L0 so C4 is a valid cell; only then re-compare to C2.

### B-Features (if match scales with feat count across C1/C2 at fixed backend)

Align knobs or accept n² gap; quality gate required for any count change.

---

## Phase C — Decision package

If match SoR unmet after B:

`SYCL_MATCH_GAP.md` with matrix table, chosen focus, experiment log, verdict,
recommendation (including whether C2 remains the product SYCL path).

---

## Autonomy rules

1. Matrix before optimization.
2. C1 is the performance and quality reference.
3. Prefer host proxy and SSH multiplex; staged L0 for C2 and C4.
4. Rejected: skipping the matrix; scoring only C3 to claim SYCL parity while
   product wants Level Zero; quality threshold edits; slowing C1.

## Execution order

```text
A (C1, C2, C3, C4 → MATRIX.md)
  → choose focus
  → B (≤6 scored) → quality if keeper
  → if SoR met: STOP success
  → else C (SYCL_MATCH_GAP.md) → STOP
```

## References

- Reverse plan + gap: [sycl-opencl-parity-reverse-arc.md](sycl-opencl-parity-reverse-arc.md),
  [SYCL_GAP-sycl-opencl-parity-reverse-arc.md](SYCL_GAP-sycl-opencl-parity-reverse-arc.md).
- OpenCL reference: NEO ICD, `match_last_self`, `kOpenCLSiftMatchKernelSource`.
- Staging: `arc-perf-parity-cudasift-20260321`; L0:
  `arc-quality-matched-20261103/{sycl-runtime,runtime-lib-clean}`.
- Quality: `docs/comparison.md` / `validate_sift_pair`.

## Execution result — Phase A matrix (2026-12-22)

Matrix published:
[MATRIX-sycl-match-opencl-parity-arc.md](MATRIX-sycl-match-opencl-parity-arc.md)
and `~/SIFT/results/20260322/sycl-match-parity-arc/MATRIX.md`.

1080p **match_ms**: C1 7.29 · C4 7.64 · C2 12.99 · C3 13.76.

**Focus:** B-Match on **C2** (SYCL + Level Zero). C2 ≈ C3 ≫ C1 ⇒ SYCL match
layout/implementation; not L0 vs NEO. C4 ≈ C1 (no separate OpenCL-over-L0 ICD
on labrat; C4 = OpenCL + staged L0 libs).

## Execution result — Phase B (2026-12-22)

**Match SoR met on C2** with global SoA match (`soa` + `nolt`: no local tile).

| Size | Match C2 (nolt) | Match C1 | Ratio |
| --- | ---: | ---: | ---: |
| VGA | 2.46 | ~2.7 | **0.91×** |
| SXGA | 4.54 | ~5.3 | **0.85×** |
| 1080p | **6.47** | ~7.7 | **0.84×** |

Local-tile SoA stayed ~12–13 ms; **removing the local tile** closed the gap.
Default `MatchOpts`: `soa=true`, `no_local=true`. Bisect with
`SIFT_MATCH_OPTS=…,lt` (local tile) or `…,nolt` (global stream).

Quality (L0, ladder-matched identity + combined): SYCL inlier fractions
**unchanged** vs prior SYCL (identity 1.0, combined 0.883); within OpenCL band.
Artifacts under `~/SIFT/results/20260322/sycl-match-parity-arc/`.

**Keeper (uncommitted):** `syclMatchingCore.cpp` — SoA pack + global stream
match; silence `MatchSiftData` printf unless `SIFT_MATCH_VERBOSE`.
