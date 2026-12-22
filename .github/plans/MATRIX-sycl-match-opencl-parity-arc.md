# Four-combination match matrix (Arc labrat)

Date: 2026-12-22. Plan:
`.github/plans/sycl-match-opencl-parity-arc.md`.
Staging: `arc-perf-parity-cudasift-20260321`. Protocol: warmup 10 / runs 20,
`img1.png`.

Reproduce with the ladder bench:

```bash
./build/resolution_ladder_bench ./img1.png 10 20 matrix.json --matrix
```

That prints Extract / Match / Total tables for C1–C4 × VGA/SXGA/1080p.

## Env recipes

| Id | Pipeline | Env |
| --- | --- | --- |
| C1 | OpenCL extract+match, NEO ICD | oneAPI `setvars`; `ONEAPI_DEVICE_SELECTOR=opencl:gpu` (avoids broken system L0 in bench `print_device` only; OpenCL uses `/etc/OpenCL/vendors/intel.icd` → `libigdrcl.so`) |
| C2 | SYCL extract+match, Level Zero | staged `arc-quality-matched-20261103/{sycl-runtime/lib,runtime-lib-clean}` + `ONEAPI_DEVICE_SELECTOR=level_zero:gpu` |
| C3 | SYCL extract+match, SYCL→OpenCL | oneAPI `setvars` + `ONEAPI_DEVICE_SELECTOR=opencl:gpu` |
| C4 | OpenCL extract+match + L0 libs | same OpenCL binary as C1; staged L0 libs **prepended** to `LD_LIBRARY_PATH`; selector `opencl:gpu` |

### C4 caveat

Labrat exposes a single GPU OpenCL ICD (`intel-opencl-icd` / NEO
`libigdrcl.so`). It does **not** link or select Level Zero as an OpenCL device
backend the way SYCL does. There is no second ICD for “OpenCL-over-L0.” C4 is
therefore the closest available cell: OpenCL API with staged L0 runtime libs on
the loader path. Numerically it tracks C1 (see below).

## Results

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

1080p match ratios vs C1: C2 **1.78×**, C3 **1.89×**, C4 **1.05×**.

n² hint: `(2061/1897)² ≈ 1.18` → C1-equivalent work at SYCL feature count
≈ 8.6 ms; C2 still ~**1.5×** after that correction.

## Decision (focus)

1. **C2 ≈ C3 ≫ C1 on match** → gap is **SYCL match implementation / layout**,
   not Level Zero vs NEO for SYCL.
2. **C4 ≈ C1 on match** → putting L0 libs on the OpenCL path does not explain
   the SYCL deficit; OpenCL match stays ~7.3–7.6 ms.
3. **C2 extract ≤ C1** at 1080p → extract is not the reverse-SoR problem.
4. **C2 slightly beats C3** on match → prefer optimizing **C2 (SYCL + Level
   Zero)** as the product path.

**Phase B focus: B-Match on C2** — SoA residency + SYCL SoA match kernel on
Level Zero (mirror OpenCL CLC traffic without using the SYCL OpenCL backend).

Artifacts: `C1.txt`/`C1.json`, `C2.txt`/`C2.json`, `C3.txt`/`C3.json`,
`C4.txt`/`C4.json`, `C2-sycl-ls.txt`, `C4-clinfo.txt` in this directory.

## Phase B outcome (same day)

Focus B-Match on C2 succeeded: **global SoA match** (`nolt`) on Level Zero.

| Size | C2 match (nolt default) | C1 match | SoR |
| --- | ---: | ---: | --- |
| VGA | 2.46 | ~2.7 | pass (faster) |
| SXGA | 4.54 | ~5.3 | pass (faster) |
| 1080p | 6.47 | ~7.7 | pass (faster) |

Local-tile SoA remained ~12 ms. Quality identity/combined unchanged vs prior SYCL.
