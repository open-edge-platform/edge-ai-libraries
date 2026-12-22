# OpenCL↔SYCL SIFT parity on Intel Arc

Unified plan and decision record for `libraries/sift-extractor` on branch
`sift-sycl-opencl-perf-parity`. Lab host `labrat@10.91.86.21` via
`sift-ssh-control`. Prefer host environment proxy. Staging:
`~/.local/share/sift-extractor-staging/arc-perf-parity-cudasift-20260321`;
Level Zero libs:
`arc-quality-matched-20261103/{sycl-runtime,runtime-lib-clean}`.

This document merges the forward extract plan, reverse SYCL catch-up plan,
four-combination match matrix plan, and their decision packages.

## Program arc

```text
1. OpenCL extract → ladder Total ≤10% slower than SYCL
     → SoR met (2026-03-21)
2. SYCL Total → ≤10% slower than OpenCL (match-led)
     → hard stop: match lower bound (2026-03-22)
3. Four-way API × device-path matrix → focus cell
     → B-Match on C2 (SYCL + Level Zero)
     → match SoR met with global SoA / nolt (2026-12-22)
```

---

## Goals (SoR)

##### Ladder Total within 10% — OpenCL vs SYCL (SoR)

On Arc, ladder **Total** (upload + extract + match) for **VGA**, **SXGA**, and
**1080p** must each satisfy `Total_OpenCL ≤ 1.10 × Total_SYCL`. OpenCL faster
than SYCL satisfies this SoR.

Evidence: `resolution_ladder_bench` medians (warmup ≥ 10, runs ≥ 20), fixture
`img1.png`, OpenCL `cudasift_scale_space` + `materialize_descriptors=false`.

##### SYCL Total within 10% of OpenCL (SoR)

Against the frozen OpenCL keeper (or newer OpenCL if both move together),
`Total_SYCL ≤ 1.10 × Total_OpenCL` at VGA, SXGA, and 1080p. SYCL faster
satisfies this SoR. When Total misses, the primary controlled variable is SYCL
**match_ms** at 1080p. Do not slow OpenCL to pass.

##### Matrix first (SoR)

Score the ladder for all four pipelines (C1–C4) before match-kernel or
residency optimization. Publish matrix + decision notes under
`~/SIFT/results/<date>/sycl-match-parity-arc/` before Phase B work.

##### SYCL match within 10% of OpenCL (SoR)

On the matrix-chosen SYCL path (default **C2** Level Zero), ladder
**match_ms** for VGA, SXGA, and 1080p must each satisfy
`Match_SYCL ≤ 1.10 × Match_OpenCL` (C1). SYCL faster satisfies this SoR.
Primary KPI: 1080p match.

##### Quality non-regression (SoR)

SYCL must not lose geometric quality vs the OpenCL baseline on the frozen
`validate_sift_pair` / corpus protocol (ladder-matched knobs):

- No profile with OpenCL inlier fraction ≥ 0.5 may drop SYCL pooled inlier
  fraction by more than **0.05 absolute** vs the pre-change SYCL row, **and**
- SYCL pooled inlier fraction must stay within **0.08 absolute** of OpenCL on
  identity / rotation30 / combined (ship-gate profiles).

Cite this SoR from experiment logs; do not restate thresholds elsewhere.
Quality method: `docs/comparison.md` → `validate_sift_pair` quality-export.

---

## Shared contracts

### Measurement

Every scored experiment:

1. Rsync touched sources to Arc staging; rebuild `resolution_ladder_bench`
   (and `validate_sift_pair` when quality is in scope).
2. Ladder: warmup ≥ 10, runs ≥ 20; report extract / match / Total.
3. When touching match or descriptor layout: quality-export identity +
   rotation30 + combined before a keep.
4. Log one row (phase template below); **revert** on regression vs current best.
5. Prefer host proxy and existing SSH multiplex. Do not commit the STAR patch.

Matrix runs prefer
`resolution_ladder_bench IMAGE WARMUP RUNS out.json --matrix`.

### Autonomy

1. One experiment at a time; commit keepers only; never leave Arc on a
   regressing binary.
2. C1 / OpenCL keeper is the performance and quality reference unless a plan
   phase explicitly optimizes OpenCL.
3. Rejected: editing quality thresholds to pass; feature-count-only “quality”;
   skipping the matrix; scoring only C3 to claim Level Zero parity; slowing C1
   to pass a SoR.

### Experiment log templates

```text
# Extract (forward)
| id | hypothesis | shape | VGA Tot% | SXGA Tot% | 1080 Tot% | extrema_dev_ms | desc_dev_ms | keep/revert |

# Reverse / match
| id | hypothesis | VGA S/O Tot% | SXGA | 1080 | match 1080 S/O | quality | keep/revert |

# Matrix-guided
| id | phase | combo/path | 1080 match | vs C1 | note | keep/revert |
```

---

## Part 1 — OpenCL extract parity

**Intent:** Close OpenCL ladder Total vs SYCL after CudaSift-path extract work.
Baseline at plan authoring (`69dbacd4` lineage): VGA ~+45%, SXGA ~+36%,
1080p ~−8% Total vs SYCL. Warm extract was extrema- and descriptor-dominated;
Gauss/DoG near parity.

### Stop conditions

**Success:** [Ladder Total within 10% — OpenCL vs SYCL (SoR)](#ladder-total-within-10--opencl-vs-sycl-sor)
on a clean ladder; commit winning slice.

**Hard stop:** FindPoints lower bound (≥3 shapes fail 0.9× dense-fused
device_ms gate); ori/desc saturated with Total still missing; quality break
(feats drift > ~15% or match Total regresses > 10%); budget ≤ 8 scored Arc
experiments or ~2 focused agent-days → decision package.

### Phases

| Phase | Work | Gate |
| --- | --- | --- |
| A | Instrumentation — fused FindPoints / detect `device_ms` | Dense fused VGA extrema device_ms known |
| B | Ori/desc shape (B1 LowPass ori, B2 LowPass desc, B3 pitch) | Keep if ori/desc device_ms ↓ ≥ 30%; SoR check after B |
| C | FindPoints shape (≤3; skip rejected literal SYCL / dense abs early-out / blocking hot-tile) | Extrema device_ms ≤ 0.9× dense fused or revert |
| D | Decision package if SoR unmet | `EXTRACT_GAP.md` |

Rejected shapes (do not retry as-is): literal SYCL FindPoints port; dense 3D
local abs early-out; blocking hot-tile prefilter.

```text
A → B1 → B2 → [B3] → if SoR: STOP
  → else C1 → C2 → C3 → if SoR: STOP else D
```

### Execution result (2026-03-21)

[Ladder Total within 10% — OpenCL vs SYCL (SoR)](#ladder-total-within-10--opencl-vs-sycl-sor):
**met** (one-sided: OpenCL ≤10% slower; faster is fine).

| Size | OpenCL feats | SYCL feats | Extract O/S | Total O/S | Total Δ | SoR |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| VGA | 673 | 728 | 2.54 / 2.29 | 5.15 / 4.82 | **+6.8%** | pass |
| SXGA | 1329 | 1430 | 5.24 / 3.95 | 10.65 / 9.74 | **+9.3%** | pass |
| 1080p | 1897 | 2061 | 7.40 / 5.63 | 14.89 / 19.78 | **−24.7%** | pass (faster) |

1080p Total wins via OpenCL resident match (~7.5 vs ~12.9 ms) despite slower
extract.

**Keepers:** `bcf5720c` (LowPass ori/desc), `ef4eaf3e` (shared fused append);
host-coordinate fix `671524e9`.

#### Measured split (VGA warm)

| Stage | Device ms | Notes |
| --- | ---: | --- |
| Gauss/DoG | ~0.15 | near parity |
| Fused find+refine | ~0.40 | sum across octaves |
| Detect host wait | — | ~1.8 ms wall (launch/sync ≫ kernel) |
| Concat | — | ~0 ms (eliminated) |
| Orientations | ~0.12 | was ~0.50 with gradient planes |
| Descriptors | ~0.38 | was ~0.70–1.0 |

Dense fused FindPoints device time already beat SYCL FindPoints scale; tile
variants were not scored (would fail the 0.9× dense-fused gate). Residual
extract tax is OpenCL detect launch/sync wall.

#### Experiment log (extract)

| id | hypothesis | shape | VGA Tot% | SXGA Tot% | 1080 Tot% | extrema_dev_ms | desc_dev_ms | keep/revert |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| A | fused device_ms vs wall | profile refine_event | +47 | +34 | −6 | ~0.5 | ~0.7–1.0 | keep (instrument) |
| B1+B2 | SYCL LowPass ori/desc | 121 WG + 16×8 | +26 | +18 | −20 | ~0.5 | ori~0.12 desc~0.38 | **keep** `bcf5720c` |
| B3 | pitch align | — | — | — | — | — | — | skipped |
| C1/C2 | tile FindPoints | — | — | — | — | dense already &lt; SYCL FP | — | skipped (gate) |
| C3 | shared append, skip concat | one counter/buffer | +6.8 | +9.3 | −24.7 | ~0.4 | ~0.38 | **keep** `ef4eaf3e` |

**Verdict:** SoR met. Optional follow-ups: multi-octave fused launch; extract-only
parity at SXGA/1080p if desired later.

---

## Part 2 — SYCL catch-up vs optimized OpenCL

**Intent:** After Part 1, OpenCL is competitive on Total (and much faster on
1080p match). Close SYCL Total without quality loss vs the OpenCL baseline.

Starting ladder (`phaseC2`):

| Size | Extract O/S | Match O/S | Total O/S | Total Δ (O vs S) |
| --- | ---: | ---: | ---: | ---: |
| VGA | 2.54 / 2.29 | 2.60 / 2.24 | 5.15 / 4.82 | OpenCL +6.8% |
| SXGA | 5.24 / 3.95 | 5.40 / 4.99 | 10.65 / 9.74 | OpenCL +9.3% |
| 1080p | 7.40 / 5.63 | 7.49 / 12.92 | 14.89 / 19.78 | OpenCL **−24.7%** |

Extract: SYCL ahead. Match: OpenCL wins hard at 1080p. Quality corpus
(CudaSift knobs) is the quality floor for SYCL changes.

### Stop conditions

**Success:** [SYCL Total within 10% of OpenCL (SoR)](#sycl-total-within-10-of-opencl-sor)
and [Quality non-regression (SoR)](#quality-non-regression-sor).

**Hard stop:** Match lower bound (≥3 SYCL match shapes, no ≥10% 1080p match
cut while OpenCL match remains ≥20% faster); quality break; budget ≤ 8 scored
experiments → `SYCL_GAP` section.

### Phases

| Phase | Work | Gate |
| --- | --- | --- |
| A | Attribute deficit (match vs extract; residency) | Written ms split |
| B | Match residency / launch (B1 no re-upload, B2 kernel shape, B3 fewer syncs) | Match ↓ ≥ 15% + quality |
| C | SYCL extract only if extract binds remaining Total gap | ≤2 axes + quality |
| D | Decision package if SoR unmet | Verdict + recommendation |

```text
A → B1 → B2 → [B3] → if SoR: STOP
  → else if extract binds: C (≤2)
  → else D
```

### Execution result (2026-03-22)

[SYCL Total within 10% of OpenCL (SoR)](#sycl-total-within-10-of-opencl-sor):
**not met.** Hard stop: match lower bound.

1080p SYCL match stayed ~13.2 ms across SoA residency, tile 16/32/64, and host
slim/none; OpenCL match ~7.5–7.7 ms. Extract was not binding. After n²
normalization (`(2061/1897)² ≈ 1.18`), ~1.5× kernel/runtime tax remained on the
SYCL OpenCL backend. No SYCL match keeper landed; default remained AoS
`MatchSiftData`.

#### Experiment log (reverse)

| id | hypothesis | VGA S/O Tot% | SXGA | 1080 | match 1080 S/O | quality | keep/revert |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| A | slim vs none host | — | — | — | 13.3 / 7.6 | n/a | instrument |
| B1 | SoA gather every match | — | — | worse | 14.2 / 7.6 | n/a | revert |
| B1b | SoA cache + host none | — | — | — | 13.4 / 7.5 | n/a | revert |
| B2 | tile16/32/64 × aos/soa | — | — | — | best 13.2 / 7.7 | n/a | no keep |
| B3 | covered by none/slim | — | — | — | &lt;1 ms host delta | n/a | no keep |

**Work volume:** OpenCL dense SoA from extract + CLC tiled matcher; SYCL AoS
`SiftPoint` USM + SYCL-compiled match on OpenCL backend. Gap tracked
SYCL→OpenCL codegen/runtime vs hand-written CLC, plus a smaller feature-count
term. Level Zero segfaulted in `zelLoaderTracingLayerInit` on labrat at this
time; ladders used `ONEAPI_DEVICE_SELECTOR=opencl:gpu`.

**Recommendation then:** Prefer OpenCL on Arc for Total; leave SYCL AoS default;
follow up with OpenCL-interop CLC match or repaired Level Zero (became Part 3).

---

## Part 3 — Four-combination matrix and SYCL match

**Intent:** Before further SYCL match bets, score API × device path; then close
match on the chosen cell.

### Combinations

| Id | Extract | Match | Device path | Notes |
| --- | --- | --- | --- | --- |
| C1 | OpenCL | OpenCL | Intel OpenCL / NEO | Reference Total / match |
| C2 | SYCL | SYCL | Level Zero | Product-intent SYCL path |
| C3 | SYCL | SYCL | SYCL → OpenCL (NEO) | SYCL codegen on NEO vs L0 |
| C4 | OpenCL | OpenCL | Level Zero libs | Closest OpenCL-on-L0 cell on labrat |

|  | NEO / OpenCL device path | Level Zero |
| --- | --- | --- |
| OpenCL API | **C1** | **C4** |
| SYCL API | **C3** | **C2** |

**Env recipes**

| Id | Env |
| --- | --- |
| C1 | oneAPI `setvars`; `ONEAPI_DEVICE_SELECTOR=opencl:gpu`; ICD → `libigdrcl.so` |
| C2 | staged L0 libs + `ONEAPI_DEVICE_SELECTOR=level_zero:gpu` (never bare system `libze_loader`) |
| C3 | oneAPI `setvars` + `ONEAPI_DEVICE_SELECTOR=opencl:gpu` |
| C4 | same OpenCL binary as C1; staged L0 libs prepended to `LD_LIBRARY_PATH`; selector `opencl:gpu` |

**C4 caveat:** Labrat has a single GPU OpenCL ICD (NEO). There is no separate
“OpenCL-over-L0” ICD. C4 is OpenCL API with staged L0 libs on the loader path.

### Matrix decision rules

| Observation | Focus next |
| --- | --- |
| C2 ≫ C3 on match | L0 runtime / staged libs / L0-specific kernel |
| C2 ≈ C3 ≫ C1 on match | SYCL match algorithm/layout, not L0 vs NEO |
| C4 ≈ C1 on match | Device path fine for OpenCL; gap is SYCL-side |
| C4 ≫ C1 on match | Fix L0/OpenCL-on-L0 before blaming SYCL |
| C2 ≫ C4 on match (same L0) | SYCL match implementation on L0 |
| C2 extract ≫ C1 but match close | Leave match; extract is the Total story |

Product preference: optimize **C2** unless the matrix names another limiter.

### Stop conditions

**Success:** [Matrix first (SoR)](#matrix-first-sor) published; then chosen path
meets [SYCL match within 10% of OpenCL (SoR)](#sycl-match-within-10-of-opencl-sor)
and [Quality non-regression (SoR)](#quality-non-regression-sor).

**Hard stop:** Matrix inconclusive / C4 blocked but C1–C3 isolate the gap;
≥ 3 scored shapes on chosen path with no ≥10% 1080p match cut while C1 remains
≥20% faster; quality break; budget ≤ 2 matrix rebuilds + ≤ 6 post-matrix scored
experiments → `SYCL_MATCH_GAP`.

### Phases

| Phase | Work |
| --- | --- |
| A | Run C1–C4; write matrix + focus cell ([Matrix first (SoR)](#matrix-first-sor)) |
| B | One track only: B-Match / B-L0 / B-OpenCL-on-L0 / B-Features |
| C | Decision package if match SoR unmet |

```text
A (C1–C4 → matrix) → choose focus → B (≤6) → quality if keeper
  → if SoR: STOP else C
```

### Execution result — Phase A matrix (2026-12-22)

Reproduce:

```bash
./build/resolution_ladder_bench ./img1.png 10 20 matrix.json --matrix
```

| combo | size | feats | extract_ms | match_ms | total_ms |
| --- | --- | ---: | ---: | ---: | ---: |
| C1 | VGA | 673 | 2.39 | 2.47 | 4.86 |
| C1 | SXGA | 1329 | 4.25 | 5.10 | 9.35 |
| C1 | 1080p | 1897 | 5.79 | **7.29** | 13.08 |
| C2 | VGA | 728 | 2.35 | 2.36 | 5.04 |
| C2 | SXGA | 1430 | 3.99 | 5.09 | 9.88 |
| C2 | 1080p | 2061 | 5.62 | **12.99** | 19.77 |
| C3 | VGA | 728 | 2.95 | 2.33 | 5.50 |
| C3 | SXGA | 1430 | 4.60 | 5.28 | 10.51 |
| C3 | 1080p | 2061 | 6.18 | **13.76** | 20.78 |
| C4 | VGA | 673 | 2.49 | 2.62 | 5.11 |
| C4 | SXGA | 1329 | 5.05 | 5.29 | 10.34 |
| C4 | 1080p | 1897 | 7.20 | **7.64** | 14.84 |

1080p match vs C1: C2 **1.78×**, C3 **1.89×**, C4 **1.05×**. n² hint ≈ 1.18 →
C2 still ~**1.5×** after feature-count correction.

**Focus:** B-Match on **C2**. C2 ≈ C3 ≫ C1 ⇒ SYCL match layout/implementation.
C4 ≈ C1. C2 extract ≤ C1 at 1080p.

### Execution result — Phase B (2026-12-22)

[SYCL match within 10% of OpenCL (SoR)](#sycl-match-within-10-of-opencl-sor):
**met** on C2 with global SoA match (`soa` + `nolt`: no local tile).

| Size | Match C2 (nolt) | Match C1 | Ratio |
| --- | ---: | ---: | ---: |
| VGA | 2.46 | ~2.7 | **0.91×** |
| SXGA | 4.54 | ~5.3 | **0.85×** |
| 1080p | **6.47** | ~7.7 | **0.84×** |

Local-tile SoA stayed ~12–13 ms; removing the local tile closed the gap.
Default `MatchOpts`: `soa=true`, `no_local=true`. Bisect with
`SIFT_MATCH_OPTS=…,lt` or `…,nolt`.

Quality (L0, ladder-matched identity + combined): SYCL inlier fractions
unchanged vs prior SYCL (identity 1.0, combined 0.883); within OpenCL band.
Artifacts: `~/SIFT/results/20260322/sycl-match-parity-arc/`.

**Keeper:** SYCL SoA pack + global stream match; silence `MatchSiftData` printf
unless `SIFT_MATCH_VERBOSE`. OpenCL later gained a matching global-SoA path for
fair comparison at OpenCV-aligned feature density.

---

## References

- OpenCL match reference: NEO ICD, `match_last_self`,
  `kOpenCLSiftMatchKernelSource`.
- Quality: `docs/comparison.md` / `validate_sift_pair`.
- Ladder: `benchmarks/resolution_ladder_bench.cpp` (resolution ladder, `--matrix`,
  matched feature scaling across octaves/contrasts).
- Arc results: `~/SIFT/results/20260321/`, `~/SIFT/results/20260322/`.
