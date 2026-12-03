---
name: vlm-model-selector
description: "Select a Vision-Language Model (VLM) for a vision analytics task (captioning, VQA, OCR/document understanding, chart/table reading, grounding, counting, multi-image or video reasoning), constrained to Intel Core Ultra (NPU/iGPU) and discrete Arc GPUs. Use when a user asks to pick/recommend a VLM, needs a model that is accurate, compute-fit, and usably licensed for Core Ultra/Arc, or asks for a vision analytics pipeline where a VLM is one component (e.g. alongside detection/tracking, audio, or identity-matching). First decomposes the task into its component capabilities, elicits requirements, then evaluates a user-provided shortlist or runs an open Hugging Face Hub search. Produces a set of options with pros/cons rationale, not a forced ranking, and names non-VLM pipeline components explicitly when the task only partially needs a VLM. DO NOT USE FOR: training/fine-tuning a model, text-only LLM selection, or a classical CV model (YOLO/CLIP) with no language output needed."
license: Apache-2.0
metadata:
  version: "1.0.0"
  tags: "vlm vision-language-model model-selection intel-core-ultra npu igpu arc xe-gpu data-center-gpu openvino huggingface"
---

<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# VLM Model Selector for Intel Core Ultra and Discrete GPUs

This skill helps you pick a Vision-Language Model for someone's vision
analytics task. The short version: break the task into what it actually
needs, ask for anything missing, search the Hugging Face Hub (or evaluate
models the user already has in mind), check whether each candidate really
runs well on the target Intel hardware, read the actual license text, and
hand back a few good options with honest trade-offs rather than a single
unexplained pick. It covers Core Ultra's integrated NPU and iGPU, plus
Intel's discrete Arc and Arc Pro GPUs.

You'll need network access to huggingface.co and to the OpenVINO
supported-models page — fetch the exact URL below rather than one you
remember, since OpenVINO reorganizes its docs between releases:
https://docs.openvino.ai/nightly/documentation/compatibility-and-support/supported-models.html

`references/` holds some seed data to speed things up, but treat all of it
as a dated snapshot rather than ground truth. It's there to point you in the
right direction, not to replace the live checks described below.

**Currency rule, worth keeping in mind through all of this:** don't trust a
remembered model generation, license, or OpenVINO-support claim, whether it
comes from training data or from an example used somewhere in this skill's
own text. Model families ship new generations every few months, so before
you shortlist or finalize anything, go check the family's Hub page sorted by
recency.

## When to use this

- The user wants to add image/video understanding and needs an actual model
  recommendation.
- They mention Core Ultra, NPU, iGPU, Arc, Xe, OpenVINO, or "edge" deployment
  alongside a vision task.
- They name a specific model and ask whether it'll run on their hardware —
  treat that as a one-model shortlist (Step 3) rather than searching from
  scratch.
- The task only partially needs a VLM — maybe it also needs
  detection/tracking, audio, or identity matching. Still use this skill for
  the VLM part, per Step 1's decomposition, and call out the non-VLM pieces
  explicitly instead of quietly answering a narrower question than what was
  asked.
- Skip this skill if there's no language-output requirement at all (pure
  classification or detection) — point toward a lighter CV-only pipeline
  instead (see Edge cases).

## Procedure

### Step 1 — Decompose the task, then ask what's missing

Before you go searching, get these details from the user, ideally in one
compact round of questions rather than one at a time.

**Start by breaking the task apart.** Most "pick me a VLM" requests actually
bundle a few different capabilities together, and it's worth sorting out
which ones are really here:
- Visual description, captioning, VQA, grounding — this is the skill's bread
  and butter, a VLM handles it directly.
- Counting, detection, tracking, or timing/proximity logic (like "is this
  person unattended for N seconds" or "how many vehicles") — this isn't a
  VLM's job. Point toward a specialist detection model plus a rule engine
  instead.
- Audio or speech content — tone of voice, word choice, conversation
  quality — none of that lives in a vision-only VLM. If it's there, widen
  Step 4's search to omni/audio-capable models, or pair a vision-only VLM
  with a separate ASR component.
- Identity or biometric matching — don't assume the VLM is doing this. Face
  recognition and a non-biometric alternative (badge, zone, schedule
  correlation) are a real trade-off worth surfacing to the user, since one
  is consent-sensitive in a way the other isn't.
- Anything no public VLM is actually good at yet — open-ended anomaly
  judgment, pixel-level segmentation, subjective scoring like
  "friendliness." Flag it (see Edge cases) rather than letting the final
  answer imply a model solves it reliably.

Tell the user what you found before moving on. If it's purely visual
description or VQA, this is a single-model pick. If it also needs detection,
audio, or identity work, say so plainly — the deliverable is really a small
pipeline, and part of your job is naming the non-VLM pieces too, not just
the model.

What you need before searching:
- **What the model should actually do** — "describe safety-vest compliance
  in a factory frame," "answer questions about a scanned invoice,"
  "summarize a 30-second clip," that kind of specificity.
- **Input modality** — a single image, several images per request, or video
  (and if video, whether it's a live stream with sampled frames or short
  clips).
- **Output shape** — free text, structured JSON for downstream code,
  bounding boxes, or a fixed label set.
- **Target device tier** — Core Ultra NPU-only (smallest budget, lowest
  power), Core Ultra iGPU (more room), or a discrete Arc GPU (A-/B-Series or
  Arc Pro, dedicated VRAM, the largest budget), or "whichever fits best." If
  nobody knows, assume a hybrid Core Ultra Series 2/3 system with 16–32 GB
  RAM and say so in the final answer.
- **Where the compute actually sits relative to the camera** — is the Intel
  device physically on the sensor (power, weight, thermal, and connectivity
  all tight — think handheld, vehicle, robot, or drone), or a nearby gateway
  with a lot more headroom? This decides which end of the device budget
  above is realistic, and whether the link to the sensor is itself a
  bottleneck.
- **Data sensitivity** — does the footage show identifiable people,
  vehicles, plates, or anything else personal, or monitor a public or
  private space? Treat this as surveillance-adjacent for the license check
  (`references/license-taxonomy.md`) regardless of how the user answers the
  deployment question below. Infer it from the task itself and confirm —
  people often don't think to flag their own project as "surveillance."
- **Does the output feed a consequential decision?** Employment, access,
  legal, financial, anything law-enforcement-adjacent, where a real person's
  stakes are on the line. If so, this needs its own callout: name the risk
  categories that actually apply (biometric handling if identity matching is
  involved, recording consent if audio's involved, human-oversight
  expectations under something like the EU AI Act), and make sure a
  human-in-the-loop recommendation makes it into Step 6.
- **Alert semantics**, if the task involves flagging anything unusual: is
  "unexpected" a fixed list of conditions ("wrong-way driving," say), or
  truly open-ended ("anything weird")? Open-ended alerting is a known weak
  spot for off-the-shelf VLMs (see Edge cases), so say that plainly rather
  than implying the right model choice fixes it. If it's a fixed list, get
  the actual list before you go searching — both prompt design and any
  accuracy check depend on knowing the real trigger conditions.

Good to have, but don't block on them:
- An accuracy bar, if there is one — a specific benchmark number, or "best
  effort within the constraints."
- A latency or throughput target.
- Offline, commercial, or data-residency constraints — these affect the
  license question.
- Languages needed beyond English.
- A size ceiling, or whether quantization (INT4/INT8) is on the table.

### Step 2 — Shortlist or open search?

Ask directly, before doing any searching:

- "I already have candidates in mind" — the user wants specific models
  evaluated against the four vectors below.
- "Search broadly" — no particular family in mind, look across the Hub.

If the user isn't sure, default to open search (that's the core of what
this skill does) but mention that naming candidates up front is faster if
they already have something in mind. Whichever they pick:

- Shortlist → Step 3 (Branch A).
- Open search → Step 4 (Branch B).

### Step 3 — Branch A: evaluating a shortlist the user already has

1. Get the exact list. If someone names a family informally ("the latest
   vision model from <vendor>"), resolve it to a precise Hub repo id by
   checking that family's org page sorted by recency — per the Currency
   rule, never from memory or from an example used in this skill's text —
   and tell the user exactly which checkpoint you landed on. If they named
   an older generation on purpose, go with it, but mention a newer one
   exists if you find one. If a named model doesn't turn up on the Hub, say
   so rather than quietly dropping it.
2. Don't go looking for new candidates here — the point of a shortlist is
   that the scope is exactly what the user named, plus maybe sibling sizes
   of the same family if they seem open to it (check first).
3. Apply the same compute-fit tiers and license buckets used in Branch B
   (Step 4.2), just scoped to this list, then run the full model-card
   review from Step 5 on each one.
4. Use the Open VLM Leaderboard entry if one exists for a named model;
   otherwise fall back to the model's own self-reported numbers, clearly
   labeled as such.
5. If none of the candidates clear the license or compute-fit gates, say
   that plainly rather than quietly recommending the least-bad option, and
   offer to switch to an open search instead.
6. Move to Step 6 with just this list.

### Step 4 — Branch B: searching the Hub

1. **Cast a wide net first.** Query the Hub filtered on
   `pipeline_tag=image-text-to-text` (also `any-to-any`, or whatever the
   right omni/audio tag is, if Step 1 turned up an audio requirement),
   sorted by trending, downloads, or recency, and cross-check the
   [Open VLM Leaderboard](https://huggingface.co/spaces/opencompass/open_vlm_leaderboard).
   Treat `references/candidate-vlm-families.md` as a head start, not the
   limiting set — a new or obscure model the live search turns up is just
   as eligible. The Hub's own search mostly matches on model id and tags
   rather than scanning every README, so "open" here means a bounded
   top-of-funnel (the top 50–100 under the right tag, plus leaderboard
   entries), not an exhaustive sweep of the whole Hub. For every family that
   comes up, check its actual current generation live — don't let whichever
   checkpoint you happen to remember best stand in for the current lineup.
   It's also worth explicitly searching for a domain specialist if Step 1's
   decomposition points at a known vertical — driving, medical imaging,
   document/OCR, retail, industrial inspection, agriculture, that sort of
   thing. A specialist can genuinely outperform a generalist on the actual
   judgment the task needs, even if under the hood it's a fine-tune of a
   familiar base model, and it's easy to miss this if you only search the
   usual general-purpose families.
2. **Do a cheap first pass before any deep review.** For each candidate:
   - License: bucket a clearly-tagged permissive license (Apache-2.0, MIT,
     BSD) straight from the tag. If the tag is `other` or missing, follow
     `license_link`/`license_name` to the actual text — this is a quick
     check, not the full Step 5 review — and bucket it per
     `references/license-taxonomy.md`. Don't exclude a candidate just
     because the tag looked ambiguous; only exclude once the text itself
     can't be found or conflicts with the deployment.
   - Compute fit: **Validated** if the architecture is explicitly on the
     OpenVINO supported-models page (fetch the real URL, don't go off
     memory), **Plausible** if the architecture resembles something already
     validated (a fine-tune of a supported base, say), or **Unknown** for
     anything genuinely novel.
   Narrow the list down to roughly 8–10 candidates that clear the license
   gate and land in Validated or Plausible tier. Only keep an Unknown-tier
   candidate if nothing else qualifies, and say explicitly that it's a
   stretch option.
3. **Run a feasibility probe on anything Plausible or Unknown that still
   looks promising.** Actually try
   `optimum-cli export openvino --model <id> --weight-format int4 <dir>`
   (or check the model's Hub discussions for an existing community export)
   before recommending it — don't infer compute fit from metadata alone at
   these tiers. Leave `--trust-remote-code` off by default; if the export
   fails because the architecture needs custom code, see
   `references/model-handling-procedures.md` before trying again with it.
4. **Accuracy, with a sensible fallback chain.** Leaderboard numbers
   (third-party verified) come first — for video tasks that means a
   video-specific leaderboard, not just the general Open VLM Leaderboard
   (more on this in Step 5). If there's no leaderboard entry, fall back to
   self-reported model-card numbers, labeled as such, or failing that,
   adoption signals like downloads and recency as a weak proxy. Don't
   present any of these as equivalent to a verified score. One wrinkle worth
   naming explicitly: always recommend the newest generation you've
   verified live at the size you need, and if that exact checkpoint has no
   published numbers yet, you can cite the same size from whichever
   generation *does* have numbers — just name both checkpoints and label it
   a cross-generation proxy, rather than quoting an older model's number as
   if it belonged to the new one.
5. **Treat long-tail models with extra care.** Anything about an unfamiliar
   candidate — size, license, capability claims, OpenVINO compatibility —
   should come from a source you actually fetched this conversation, not
   recalled from training. This is really the same Currency rule applied
   beyond just the generation number.
6. Move the triaged ~8–10 into Step 5, then Step 6.


### Step 5 — Reading each candidate's model card

For every shortlisted candidate (Branch A's list, or Branch B's triaged
set), open the Hub card and pull out:

- **Task relevance.** Does the intended-use section and the capability tags
  actually claim what this task needs? For a specialist model found via
  Step 4's vertical search, go one step further than the label: check
  whether its training and benchmark scenario — camera angle, sensor type,
  environment — actually matches the user's deployment. A model can say
  "driving" on paper while its real training data is forward-facing dashcam
  footage, which is a different problem from, say, an aerial drone looking
  down at an intersection, and the capability label alone won't tell you
  that.
- **Accuracy.** Third-party leaderboard numbers beat self-reported ones,
  since the latter can be cherry-picked. Match the benchmark to the task —
  OCRBench or DocVQA for documents, ChartQA for charts, MMMU/MMBench for
  general reasoning, MVBench or Video-MME for video. For video tasks
  specifically, the general Open VLM Leaderboard is often thin on video
  coverage, so check a video-specific leaderboard (Video-MME, MVBench,
  TempCompass, LongVideoBench — a few examples, not an exhaustive list;
  `references/candidate-vlm-families.md` has notes on how to actually fetch
  these) before falling back to a weaker signal.
- **Compute fit.** Parameter count, available precisions (fp16/bf16, and
  critically int8/int4 or an existing OpenVINO IR or GGUF release), max
  image resolution or tiling behavior, and video frame-count support. Check
  this against `references/intel-core-ultra-compute-envelope.md`, which
  covers both Core Ultra's NPU/iGPU tiers and the discrete Arc tiers.
- **License.** Read the actual terms, not just the short tag — follow
  `license_link`/`license_name` if it says `other`, and watch for
  acceptable-use riders even on licenses that sound permissive (Gemma,
  MiniCPM, and some larger Qwen variants have all carried one at different
  points). Use `references/license-taxonomy.md` to sort it into usable,
  usable-with-conditions, or not usable. If the repo is gated, check
  `references/model-handling-procedures.md` before you can even read the
  full card.
- **Maintenance.** Last update date and download/like counts — a weak but
  useful proxy for how alive the project is.

### Two things that come up sometimes — read the reference before you hit them

`references/model-handling-procedures.md` covers two situations in full,
both of which can come up during Step 5 or Step 6:
- A candidate sits behind a gate (an access-request wall). Never accept the
  gate, or ask for a token's actual value, on the user's behalf — only
  confirm that one exists.
- A candidate needs `--trust-remote-code` to export. Don't turn this on by
  default; it runs arbitrary code from the repo locally. Only add it,
  pinned to a specific commit, once the user has explicitly said yes to
  that exact revision.

Follow the reference file in full when either comes up — the summary above
isn't a substitute for it.

### Step 6 — Decision-support comparison, not a forced ranking

Compare the shortlist across the four vectors — task relevance, accuracy,
compute fit, license. Show each candidate's compute-fit tier
(Validated/Plausible/Unknown) and how confident the accuracy number is
(leaderboard-verified, self-reported, or adoption proxy), so nobody mistakes
numbers of very different reliability for equally solid evidence.

Resist collapsing this into one ranked list with a single winner. For every
candidate that clears the license and compute-fit gates, write real pros and
cons specific to this user's task and constraints, not generic strengths.
Ending up with 2–4 genuinely viable options is normal, often better than one
pick, since the user is in a better position than you are to weigh "a bit
slower but a simpler license" against "faster but needs legal sign-off." If
a particular option clearly fits a stated priority best, say so as a
conditional — "if license simplicity matters most, it's X" — never as an
unqualified "best." And if one candidate really does beat everything else on
every vector, say that too, but let it be something you observed, not
something you assumed going in.

If Step 1 flagged a consequential-decision context, add auditability as its
own vector in the comparison: a pipeline with separate, inspectable steps is
usually easier to defend in a review or dispute than one opaque end-to-end
model, even if the opaque model scores better everywhere else. Call that
trade-off out by name.

For every viable option, include:
- Where it should run and why, based on Step 1's answer about compute
  placement.
- The expected export path, e.g.:
  ```bash
  optimum-cli export openvino --model <hf-model-id> --weight-format int4 <output-dir>
  ```
  Leave `--trust-remote-code` out of this by default; if the architecture
  genuinely needs it, say so and point to
  `references/model-handling-procedures.md` instead of quietly adding the
  flag.
- Any export caveats the OpenVINO supported-models page notes for that
  architecture — a required `transformers` pin, an extra package, that kind
  of thing.

### Step 7 — Present it

The comparison and the pros/cons for each viable option are the actual
deliverable here, not a one-line verdict. Say upfront whether this came from
a user-provided shortlist or an open search, so the user knows what was and
wasn't covered. Only write the analysis to a file if asked — don't create
one unprompted.

### Before you hand this over, check yourself

A model running this skill can usually reason its way to a sensible pipeline
shape on its own. What it can't do from memory alone is guarantee that a
checkpoint it names is still the current generation, still carries the
license it remembers, or genuinely has the OpenVINO support it's assuming —
that always takes the live checks described above, no matter how capable
the model is. This checklist exists so that guarantee holds even when a
smaller or faster model is running the skill and might not carry every
earlier instruction all the way through a long procedure. Go through it
before answering; if something's missing, go back and fix it rather than
shipping an incomplete answer.

- [ ] Said what the decomposition found — pipeline or single model.
- [ ] Covered every required Step 1 item: compute placement, data
      sensitivity, the consequential-decision check, alert semantics where
      relevant.
- [ ] Every candidate has a stated compute-fit tier and how it was
      determined.
- [ ] Every candidate's license came from the actual text, not just the
      tag, and is bucketed per `references/license-taxonomy.md`.
- [ ] For video tasks: checked a video-specific leaderboard before falling
      back to a weaker accuracy signal.
- [ ] Ran the bias check from the Notes below — is the shortlist skewed
      toward one family, and if so, is that because it actually scored
      best?
- [ ] The answer is a set of options with trade-offs, not a forced ranking,
      unless one candidate genuinely dominated everything (and that's
      stated as an observation, not an assumption).
- [ ] If this is a consequential-decision context: named the risk
      categories and included a human-in-the-loop recommendation.
- [ ] Included deployment notes — export command, device placement — for
      every viable option, not just the top one.

## Examples

### Industrial defect description on an NPU-only edge box

**Input:** "...describes visible defects in a short sentence, running on an
NPU-only Core Ultra box with no internet access at runtime."

**What a good answer looks like:** Open search → 3–5 current-generation ~2B
candidates, each with pros/cons on how relevant they are to defect
description (be upfront that this is general captioning/VQA, not a
dedicated defect benchmark), accuracy proxies from MMBench/MMMU, NPU fit at
INT4, and license — using a clearly labeled cross-generation proxy if the
current generation's numbers aren't published yet. 2–3 options with export
commands, not a single forced pick, and a note that offline operation means
the model has to be pre-downloaded since there's no runtime internet access.

### Checking a single named model

**Input:** "Will `<org>/<Model>-7B-Instruct` run on my Core Ultra 7 laptop's
iGPU for a document-QA chatbot?"

**What a good answer looks like:** Branch A, one item, skip Step 4
entirely. Confirm OpenVINO support, the exact license for this specific size
and variant, and whether INT4 fits a typical iGPU budget. Report fit or
no-fit with reasoning and the export command, and check the family's Hub
page for whether a newer generation exists worth surfacing as an
alternative.

## Edge cases

- **Nothing satisfies every constraint:** relax the compute tier first (NPU
  → iGPU → Arc) before touching accuracy or license, and say plainly what
  you traded off.
- **The task doesn't actually need a VLM** (pure counting or
  classification, no language output): say so, and point to a lighter
  detector or classifier instead.
- **A candidate is gated or its license is ambiguous:** don't make it the
  primary recommendation for public or commercial use without flagging the
  issue; see `references/model-handling-procedures.md` if it's gated.
- **A named model isn't on the OpenVINO-validated list:** not a dealbreaker
  on its own — treat it as Unknown or Plausible tier and offer a validated
  fallback alongside it.
- **Every candidate on a user-provided shortlist fails gating:** say so, and
  offer an open search instead of quietly picking the least-bad option.
- **The user isn't sure whether to give a shortlist or let you search:**
  default to an open search and explain why.
- **The task needs something no public VLM reliably does** (pixel-level
  segmentation, for instance): say so, and suggest pairing a specialist CV
  model with a VLM for the language part.
- **Open-ended anomaly or novelty alerting:** this isn't a benchmarked
  capability. Suggest reframing it as a closed, enumerable set of
  conditions, and note that trusting it in practice needs validation on the
  user's own footage plus supporting logic — windowing, de-duplication,
  human review — well beyond just picking the right model.
- **A sensor-mounted or mobile platform** (drone, vehicle, robot, wearable):
  confirm compute placement from Step 1 before sizing anything — a
  camera-side embedded system has a much tighter power and thermal budget
  than a nearby gateway watching the same feed.
- **The newest generation of a family has no published benchmark or
  compute-fit data yet:** don't quietly fall back to an older generation
  instead. Recommend the verified-newest checkpoint, cite an older
  same-size sibling's numbers as a clearly labeled proxy, and suggest an
  actual eval pass or export probe before leaning on the proxy numbers.

## Notes

- Benchmarks and leaderboard standings move fast. Always date any number
  you cite, and remind the user that production accuracy should be checked
  against their own data before they deploy.
- If something in this conversation was already established earlier — a
  generation, a license, a benchmark number — and real time has passed
  since (a new day, or the user coming back after a gap), treat it as due
  for a quick re-check rather than reusing it as-is.
- The three reference tables under `references/` are dated snapshots meant
  to jump-start the search, not a replacement for the Currency rule's live
  verification.
- Any family or model name used as an example anywhere in this skill's
  text, including the order families appear in reference tables, carries no
  ranking signal. Judge every family purely on how it scores against the
  four vectors for this particular task, and before presenting a shortlist,
  take a second to check whether it's unintentionally skewed toward one
  family — if it is, make sure that's because it genuinely scored best, not
  just because it's the name you happened to think of first.
