# SYCL catch-up vs OpenCL — decision package

Date: 2026-03-22 (agent run). Branch `sift-sycl-opencl-perf-parity`.
Plan: `.github/plans/sycl-opencl-parity-reverse-arc.md`.
OpenCL reference: keepers from the forward plan (`bcf5720c`, `ef4eaf3e`, `671524e9`).

## SoR outcome

[SYCL Total within 10% of OpenCL (SoR)](../../../../open-edge-platform/sapoluri/edge-ai-libraries/.github/plans/sycl-opencl-parity-reverse-arc.md#sycl-total-within-10-of-opencl-sor): **not met**.

Hard stop **Match lower bound** triggered: ≥3 distinct SYCL match shapes (SoA
residency, tile 16/32/64, host slim/none) left 1080p SYCL match within ~4% of
the pre-change ~13 ms band. OpenCL match stayed ~7.5–7.7 ms (≥20% faster).

## Measured split

Baseline OpenCL keeper vs SYCL (`phaseC2`, and reconfirmed 2026-03-22):

| Size | Feats O/S | Extract O/S | Match O/S | Total O/S |
| --- | ---: | ---: | ---: | ---: |
| VGA | 673 / 728 | 2.5 / ~3.3 | ~2.6 / ~2.3–2.6 | OpenCL slightly ahead on Total when SYCL extract is cold |
| SXGA | 1329 / 1430 | ~5.0 / ~4.6–5.3 | ~5.2 / ~5.3 | close |
| 1080p | 1897 / 2061 | ~6.9 / ~6.2 | **7.5 / ~13.2** | OpenCL Total wins via match |

Extract is not the reverse-SoR problem: SYCL extract remains at or ahead of
OpenCL at 1080p. The Total miss is **1080p MatchSiftData**.

n² normalization at 1080p: `(2061/1897)² ≈ 1.18`. OpenCL-equivalent work for
SYCL feature count ≈ `7.6 × 1.18 ≈ 9.0 ms`. Measured SYCL match ≈ **13.2 ms**
→ ~**1.5×** residual kernel/runtime tax after feature-count correction.

## Phase A — attribution

| Hypothesis | Result |
| --- | --- |
| Host sync (slim vs none) | 1080p match 13.3 vs 13.8 ms — not the gap |
| Feature count alone | Explains ~18% of work, not the 1.7× wall ratio |
| Extract binding Total | No — SYCL extract still leads at 1080p |

Runtime note: Level Zero backend segfaults in `zelLoaderTracingLayerInit` on
this host; ladders use `ONEAPI_DEVICE_SELECTOR=opencl:gpu`.

## Experiment log

| id | hypothesis | VGA S/O Tot% | SXGA | 1080 | match 1080 S/O | quality | keep/revert |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| A | slim vs none host | — | — | — | 13.3 / 7.6 (none no win) | n/a | instrument only |
| B1 | SoA gather every match | — | — | worse | 14.2 / 7.6 | n/a | revert default |
| B1b | SoA cache + host none | — | — | — | 13.4 / 7.5 | n/a | revert default |
| B2 | tile16/32/64 × aos/soa | — | — | — | best 13.2 / 7.7 | n/a | no keep |
| B3 | covered by none/slim | — | — | — | &lt;1 ms host delta | n/a | no keep |

Best SYCL 1080p match in this budget: `tile16,vec4,none,aos` ≈ **13.23 ms**.
OpenCL resident match ≈ **7.68 ms**.

## Work volume / residency

- OpenCL: dense SoA descriptors retained from extract; CLC `match_sift_descriptors`
  tile-16 vec4; SoA result buffers; host readback of match fields only.
- SYCL: AoS `SiftPoint` (576 B/pt) device USM; SYCL-compiled match on OpenCL
  backend; optional SoA gather path did **not** beat AoS wall time (kernel_ms
  stayed ~13 ms at n=2061 even with cached gather and host none).

Conclusion: the gap is not missing residency toggles in the ladder protocol.
It tracks **SYCL→OpenCL codegen / runtime efficiency** on the same device versus
the hand-written OpenCL CLC matcher, plus a smaller feature-count term.

## Verdict

SYCL match cannot reach OpenCL match latency on this Arc stack within the
planned SYCL-kernel shapes. Quality was not the blocker: no match keeper
landed, so [Quality non-regression (SoR)](../../../../open-edge-platform/sapoluri/edge-ai-libraries/.github/plans/sycl-opencl-parity-reverse-arc.md#quality-non-regression-sor)
was not re-scored for a new default.

## Recommendation

1. Keep dual backends; on Arc, prefer OpenCL when ladder **Total** (especially
   1080p match) matters.
2. Leave SYCL AoS `MatchSiftData` as default. SoA / `SIFT_MATCH_OPTS` remain for
   experiments (`soa`, `aos`, `tile*`, `none`/`slim`, `SIFT_MATCH_PROFILE=1`).
3. Outside this budget: OpenCL-interop CLC match from the SYCL OpenCL backend,
   or a fixed Level Zero runtime (loader crash blocks L0 today).
