<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Candidate VLM Families — Seed Shortlist

**Snapshot date:** 2026-11-30, cross-referenced against the canonical
[OpenVINO supported-models page](https://docs.openvino.ai/nightly/documentation/compatibility-and-support/supported-models.html)
and general Hub popularity at the time this was written. Re-fetch that exact
URL live rather than leaning on this snapshot or a remembered/guessed
OpenVINO docs URL — OpenVINO reorganizes its documentation between releases.
Treat this table as a **starting seed list, nothing more** — re-verify
license, size variants, and OpenVINO export notes live before recommending
anything, since families release new sizes on their own schedule and license
terms can differ from one size to the next within the same family.

**Read this before trusting the table below.** The "Generations observed at
snapshot time" column is a historical record, not a claim about what's
current. It just lists whatever generations had shipped as of the snapshot
date, oldest to newest. Model families ship new generations faster than this
document gets updated, so by the time you're reading this, every family
below may already have moved past the newest name listed here. Don't assume
the rightmost name in that column is "the latest" without checking — look up
each family's actual current lineup yourself (its Hub org page or release
notes, sorted by recency) before recommending anything. The oldest generation
with published benchmark numbers is still useful as a cross-generation
accuracy/compute-fit proxy when the live-verified current generation's
equivalent size doesn't have numbers yet — just don't let that turn into a
reason to recommend the older generation itself.

**The table's row order is alphabetical and means nothing beyond that** — not
a ranking, not popularity, not a preference. The same goes for how much is
written in the "Notable capabilities" cell for any given row: a longer
description reflects more distinct things that family happens to do well, not
a stronger recommendation. Don't let position in this table, or how often a
name shows up elsewhere in this skill's text, steer which families get
searched or shortlisted first — that decision should come only from how each
family actually scores against the four vectors for the task in front of you.

| Family | Generations observed at snapshot time (oldest → newest; verify live for anything newer) | Representative sizes (pattern, applies across generations) | Notable capabilities | License pattern (verify per size/generation) | OpenVINO GenAI support (validated architecture strings as of snapshot) |
|---|---|---|---|---|---|
| **DeepSeek-OCR** | DeepSeek-OCR-2 | — | Narrow, OCR/document-text-extraction specialist (single image per request) | MIT-style (DeepSeek permissive) — verify current tag | DeepSeek-OCR-2 was explicitly listed as of snapshot date, with the caveat it accepts exactly one image and has no built-in chat template. Check the live supported-models page for any generation shipped after -2. |
| **Gemma (vision)** (Google) | Gemma 3 (4B/12B/27B), Gemma 3n (E2B/E4B), Gemma4 (up to 31B) | 4B/12B/27B-class, E2B/E4B effective-param class, up to ~31B-class | General multimodal reasoning, video input, efficient "effective parameter" variants for constrained devices | Verify per generation — historically Gemma Terms of Use (a Prohibited Use Policy layered on top of the base grant, not a plain OSI license); confirm whether the specific generation and checkpoint you're citing still carries that rider or has moved to a plain license, since this has changed between generations. | gemma3/gemma3n/gemma4 conditional-generation variants were explicitly listed as of snapshot date; 3n variants fit NPU/iGPU, 27B/31B-class sizes exceed the supported discrete Arc envelope — flag as a cloud/data-center fallback case. Check the live supported-models page for any generation shipped after Gemma4. |
| **InternVL** (OpenGVLab) | InternVL2, InternVL2.5, InternVL3 | 1B, 2B, 4B, 8B, 9B, 14B | Broad VQA/grounding, strong on several leaderboard benchmarks at small sizes | Mix of MIT (code) and model-specific weight licenses depending on the base LLM used in a given size — verify per checkpoint. | Wide size range (1B–14B) was explicitly listed as of snapshot date, good coverage of NPU/iGPU tiers, with the 14B size also comfortable on a discrete Arc GPU. Requires `timm`/`einops` for export. Check the live supported-models page for any generation shipped after InternVL3. |
| **LLaVA-NeXT / nanoLLaVA** | LLaVA-v1.5, LLaVA-NeXT (Mistral/Vicuna backbones, then Llama3 backbone), nanoLLaVA/nanoLLaVA-1.5 | nanoLLaVA ~1B class; LLaVA-NeXT 7B–8B (backbone-dependent) | General VQA/captioning; nanoLLaVA targets edge/mobile explicitly | Depends on backbone LLM license (e.g., Llama Community License for Llama3-backed variants) — check the backbone, not just the vision-tower repo. | LLaVA-v1.5, LLaVA-NeXT (Mistral/Vicuna/Llama3), nanoLLaVA/nanoLLaVA-1.5 were explicitly listed as of snapshot date. Check the live supported-models page for any newer backbone/release. |
| **MiniCPM-V** (OpenBMB) | MiniCPM-V-2_6 (~8B), MiniCPM-V-4.6 (~1B), MiniCPM-V-4.7-35B-A3B (MoE) | ~1B, ~8B, MoE variants — note the 1B-class checkpoint and the 35B-A3B MoE checkpoint belong to *different* generations (4.6 vs. 4.7 respectively) as of snapshot date, not two sizes of the same release; verify current naming live. | Strong OCR/document understanding, multi-image, efficient for its accuracy class | Custom "MiniCPM Model License" — generally permits commercial use but historically required a usage-registration step for large-scale commercial use; always read the linked license, don't assume unrestricted. | MiniCPM-V-2_6, -4.6, -4.7 variants were explicitly listed as of snapshot date, with specific `transformers` version pins per variant; the 1B size fits NPU, and the 35B-A3B MoE variant exceeds the supported discrete Arc envelope — flag as a cloud/data-center fallback case. Check the live supported-models page for any generation shipped after -4.7. |
| **MiniCPM-OCR** (OpenBMB) | MiniCPM-OCR-1.0 | ~0.3B (DSpark variant), ~1B | Narrow, OCR/document-text-extraction specialist with a built-in correctness/confidence assessment — a separate product line from MiniCPM-V, not another size of it | Same "MiniCPM Model License" pattern as MiniCPM-V — verify the current text for this specific checkpoint. | New as of this snapshot; not yet confirmed on the OpenVINO supported-models page, so treat compute fit as Unknown/Plausible tier until checked live and probed with an actual export. |
| **Phi-vision / multimodal** (Microsoft) | Phi-3-vision, Phi-3.5-vision (~4.2B), Phi-4-multimodal (~5.6B) | ~4.2B (3.5-vision class), ~5.6B (4-multimodal class) | General VQA/captioning, OCR-leaning, compact size fits NPU/iGPU well | MIT | Phi-3-vision/Phi-3.5-vision/Phi-4-multimodal were explicitly listed as of snapshot date, with noted `eos_token_id` override needed for `phi3_v`, and a transformers-version patch needed for `phi4mm` export. Check the live supported-models page for any generation shipped after Phi-4-multimodal. |
| **Qwen-VL** (Alibaba) | Qwen2-VL, Qwen2.5-VL, Qwen3-VL (small sizes keep the `-VL` suffix); Qwen3.5, Qwen3.6, Qwen3.8 (larger sizes — Qwen has folded vision into its main numbered line here, with no separate `-VL` suffix) | 2B–8B still under an explicit `-VL` name (e.g. `Qwen3-VL-2B-Instruct`); newer ~27–28B checkpoints and a large MoE (`Qwen3.8-Flash-Next`, ~180B) carry no `-VL` suffix at all — don't assume the absence of "-VL" in a name means it's text-only, check the model's own pipeline tag. | Strong general VQA, document/chart understanding | Mostly Apache-2.0 for small/mid sizes; verify the specific checkpoint's license tag — some large variants or older Qwen-VL releases use a custom Tongyi Qianwen license. | Qwen2-VL, Qwen2.5-VL, Qwen3-VL were explicitly listed as of the original snapshot; the 2B–8B range covers NPU/iGPU tiers. The newer Qwen3.5/3.6/3.8-class checkpoints and the 180B MoE variant hadn't been checked against the supported-models page as of this update — treat them as Unknown tier until verified live, and note the 180B+ range exceeds the supported discrete Arc envelope regardless. |

## Video-task accuracy signal

If the task's input modality is video, the Open VLM Leaderboard referenced
above is often thin on video coverage, so check a video-specific benchmark
leaderboard separately — Video-MME, MVBench, TempCompass, LongVideoBench are
a few names observed as of the snapshot date, not an exhaustive list or a
currency claim — for each shortlisted candidate before falling back to
self-reported or adoption-proxy accuracy signals. Many of these leaderboards
are also hosted as Hugging Face Spaces, but a Space's Gradio/Streamlit UI is
usually client-rendered, so a plain webpage fetch often returns only the
title and not the actual score table. Try the benchmark's own project page
first (commonly a GitHub Pages site, e.g. `<benchmark-name>.github.io`,
findable from the benchmark's paper or GitHub repo) — it usually has a
static HTML leaderboard table that fetches cleanly. Fall back to the
Hugging Face Space only if no such project page exists, and flag the
lower-confidence extraction if the Space's content can't be read either.

## How to use this table

1. Match the "Notable capabilities" column against the task keywords from
   Step 2 of the skill to narrow things down to 3–5 plausible families.
2. For each family that matches, go to its Hub org page (or release notes)
   and work out the actual current generation live — don't assume the
   newest-looking name in the "Generations observed at snapshot time" column
   is still current, since a newer one may well have shipped since the
   snapshot date. Shortlist that live-verified current generation's
   checkpoint at the size you need, by default. Only shortlist an older
   generation when the user explicitly asked for it, or when the current
   generation fails a hard gate (license/compute-fit) that an older one
   clears — and say so explicitly when that's what happened.
3. Pick the specific size within the family using
   `intel-core-ultra-compute-envelope.md`'s guidance for the user's target
   device tier — that reference covers both Core Ultra NPU/iGPU tiers and
   discrete Arc GPU tiers.
4. Open the live Hub model card for that exact checkpoint and run Step 4 of
   the skill (license, benchmark numbers, maintenance signal) — don't treat
   the notes above as sufficient on their own. If the live-verified current
   generation's model card has no published benchmark numbers yet for the
   task's relevant metric, cite the same-size checkpoint from the newest
   generation that *does* have published numbers as an explicitly labeled
   cross-generation proxy (naming both checkpoints, e.g., "the current
   generation's 2B checkpoint has no published Video-MME number yet; using
   the prior generation's 2B checkpoint's Video-MME score as a
   same-size-class proxy") rather than silently omitting the metric or
   recommending the older generation outright.
