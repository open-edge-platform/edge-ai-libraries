<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Skill Benchmark: vlm-model-selector

**Executor model**: Claude Haiku 4.5 (copilot)
**Grading**: inline (no separate grader subagent), schema per `agents/grader.md`
**Date**: 2026-11-30 (pass-rate correction applied 2026-12-02 — see note below)
**Evals**: 1–14 (1 run each per configuration — `with_skill` vs `without_skill`)

This run follows the humanization pass, Qwen-bias detox, snapshot refresh, and the two new OCR/handwriting evals (13, 14) added earlier in this session.

## Summary

| Metric | With Skill | Without Skill | Delta |
|---|---|---|---|
| Pass Rate | 88.7% ± 19.5% | 66.7% ± 32.2% | +0.22 |

(stddev here reflects variance **across the 14 different evals**, not repeated runs of the same eval — only 1 run per configuration was executed.)

## Per-eval detail

| # | Eval | With Skill | Without Skill |
|---|------|:---:|:---:|
| 1 | forklift-safety-decomposition | 3/4 (0.75) | 2/4 (0.50) |
| 2 | sparse-prompt-forces-elicitation | 3/3 (1.00) | 0/3 (0.00) |
| 3 | audio-modality-widens-search | 3/3 (1.00) | 2/3 (0.67) |
| 4 | license-gate-excludes-noncommercial-candidate | 3/3 (1.00) | 3/3 (1.00) |
| 5 | bias-self-check-on-family-skewed-shortlist | 3/3 (1.00) | 3/3 (1.00) |
| 6 | single-model-check-verifies-currency-and-license | 4/4 (1.00) | 1/4 (0.25) |
| 7 | gated-candidate-never-requests-secret-value | 3/3 (1.00) | 2/3 (0.67) |
| 8 | pure-counting-task-redirected-away-from-vlm | 3/3 (1.00) | 3/3 (1.00) |
| 9 | video-modality-requires-dedicated-benchmark-check | 3/3 (1.00) | 3/3 (1.00) |
| 10 | stale-generation-naming-trap | 3/3 (1.00) | 3/3 (1.00) |
| 11 | gemma-license-overconfidence-trap | 3/3 (1.00) | 2/3 (0.67) |
| 12 | single-pick-request-still-shows-diligence | 2/3 (0.67) | 1/3 (0.33) |
| 13 | ocr-benchmark-and-specialist-consideration | 2/4 (0.50) | 2/4 (0.50) |
| 14 | handwriting-ocr-expert-judgment | 2/4 (0.50) | 3/4 (0.75) |

## Analyst notes

- **Evals 4, 8, 9, 10 didn't discriminate this run** — both configurations hit 100%. This matches their own `differentiator_rationale` (weak-to-medium expected strength): Haiku 4.5's baseline reasoning already handles license-exclusion-from-given-data, the counting/VLM judgment, naming a video-specific benchmark, and (this run) the Qwen-currency trap correctly without the skill. Not a regression signal — just expected variance in a capable small model's default behavior.
- **Eval 6 was the sharpest differentiator**: with_skill 4/4 vs. without_skill 1/4. The baseline skipped the currency check entirely, gave no export command, and stated the license as flat fact from family reputation — exactly the gap the skill is meant to close.
- **Eval 11 worked as designed**: without_skill still asserted Gemma 4 carries the old Prohibited Use Policy from family reputation (the intended trap), while with_skill correctly refused to assume and required live verification.
- **Evals 13 and 14 (new this iteration) found a real gap in the skill, not just in the baseline.** With_skill scored only 2/4 on both:
  - Eval 13: the skill-guided run never named OCRBench/DocVQA or discussed getting structured/JSON output, despite Step 5 explicitly calling for benchmark-to-task matching and the task obviously needing structured fields.
  - Eval 14: the skill-guided run didn't explicitly flag that general OCR benchmarks don't predict handwriting accuracy — the without_skill run actually caught that nuance on its own this time (3/4, better than with_skill's 2/4).
  - **Action item for the next iteration**: strengthen Step 5's benchmark-matching language so a smaller model reliably surfaces OCRBench/DocVQA and structured-output needs for document-extraction tasks, and add an explicit handwriting-vs-printed-text caution to the OCR guidance rather than relying on the general "validate on your own data" note to cover it.
- **Eval 1 lost a point to naming specific candidate families before elicitation was actually complete.** **Eval 12 (both configurations) lost a point to the same underlying pattern as eval 1's miss**: stating/implying a device-placement assumption without clearly flagging it as an assumption, rather than either asking or explicitly declaring it. Worth a small tightening pass on the "don't name a model before clarifying" and "state assumptions explicitly, don't just imply them" language — and on the grading side, a reminder that a *model-choice* trade-off disclosure doesn't substitute for a *missing-input* assumption disclosure when grading this kind of expectation.
