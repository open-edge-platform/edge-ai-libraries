# OpenCL↔SYCL extract parity — decision package

Date: 2026-03-21 (agent run). Branch `sift-sycl-opencl-perf-parity`.
Plan: `.github/plans/opencl-sycl-extract-parity-arc.md`.
Keepers: `bcf5720c` (LowPass ori/desc), `ef4eaf3e` (shared fused append).

## SoR outcome

[Ladder Total within 10% (SoR)](opencl-sycl-extract-parity-arc.md#ladder-total-within-10-sor): **met**.

Success is one-sided: OpenCL Total must be ≤10% slower than SYCL. OpenCL
faster than SYCL is success, not a band violation.

Final scored ladder (`phaseC2-ladder`, warmup 10 / runs 20):

| Size | OpenCL feats | SYCL feats | Extract O/S | Total O/S | Total Δ | SoR |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| VGA | 673 | 728 | 2.54 / 2.29 | 5.15 / 4.82 | **+6.8%** | pass |
| SXGA | 1329 | 1430 | 5.24 / 3.95 | 10.65 / 9.74 | **+9.3%** | pass |
| 1080p | 1897 | 2061 | 7.40 / 5.63 | 14.89 / 19.78 | **−24.7%** | pass (faster) |

1080p Total is faster than SYCL because OpenCL resident match beats SYCL
`MatchSiftData` (about 7.5 vs 12.9 ms), even though extract remains slower
(7.4 vs 5.6 ms).

## Measured split (VGA warm, profile)

After keepers (shared append + LowPass ori/desc):

| Stage | Device ms | Wall / notes |
| --- | ---: | --- |
| Gauss/DoG | ~0.15 | near parity |
| Fused find+refine | ~0.40 | sum across octaves |
| Detect host wait | — | ~1.8 ms wall (launch/sync tax ≫ kernel) |
| Concat | — | ~0 ms (eliminated) |
| Orientations | ~0.12 | was ~0.50 with gradient planes |
| Descriptors | ~0.38 | was ~0.70–1.0 |

SXGA/1080p show the same pattern: fused device time is already below a SYCL-like FindPoints ballpark (~1 ms VGA-scale); remaining extract gap is OpenCL queue/launch overhead in detect wait plus still-higher extract ms at larger sizes.

## Work volume

Dense fused FindPoints: one WI per interior DoG pixel × (scales−2), WG 256, atomic append into shared records.
SYCL FindPoints: tiled early-out, pitched DoG, far fewer successful WIs after tile reject.
OpenCL-on-Arc earlier literal tile ports were slower than dense fused (rejected shapes in the plan). Phase-A device_ms for dense fused (~0.33–0.50 ms VGA) already beats the SYCL FindPoints time scale, so C1/C2 tile variants were not scored (would fail the 0.9× dense-fused gate).

## Experiment log

| id | hypothesis | shape | VGA Tot% | SXGA Tot% | 1080 Tot% | extrema_dev_ms | desc_dev_ms | keep/revert |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| A | fused device_ms vs wall | profile refine_event | +47 | +34 | −6 | ~0.5 (fixed double-count) | ~0.7–1.0 | keep (instrument) |
| B1+B2 | SYCL LowPass ori/desc | 121 WG + 16×8 | +26 | +18 | −20 | ~0.5 | ori~0.12 desc~0.38 | **keep** `bcf5720c` |
| B3 | pitch align | — | — | — | — | — | — | skipped (B enough) |
| C1/C2 | tile FindPoints | — | — | — | — | dense already &lt; SYCL FP | — | skipped (gate) |
| C3 | shared append, skip concat | one counter/buffer | +6.8 | +9.3 | −24.7 | ~0.4 | ~0.38 | **keep** `ef4eaf3e` |

## Verdict

**SoR met.** After LowPass ori/desc and shared detect append, VGA and SXGA
Total are within 10% slower than SYCL; 1080p Total is substantially faster
(match win). Dense fused FindPoints device time is not the binding extract
constraint; detect launch/sync wall remains the main residual extract tax.

## Recommendation

1. Keep `bcf5720c` + `ef4eaf3e` on the cudasift OpenCL path.
2. Optional follow-ups: multi-octave fused launch to cut detect wait tax;
   further extract cuts at SXGA/1080p if extract-only parity is desired later.
