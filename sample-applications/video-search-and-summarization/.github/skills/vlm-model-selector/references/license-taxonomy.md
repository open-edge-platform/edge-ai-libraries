<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# VLM License Taxonomy — Public/Commercial Usability

License wording on VLM repos varies a lot, and the short Hub `license` tag
doesn't always tell the whole story. Sort each candidate into one of three
buckets before recommending it, and always read the linked license text (not
just the tag) when the tag says `other` or when the family is known to carry
an acceptable-use rider.

## Bucket 1 — Usable without special conditions

Plain OSI-approved permissive licenses with no acceptable-use policy layered
on top:

- **Apache-2.0** (common across many small/mid-size VLM checkpoints from
  several families, and many research releases)
- **MIT** (common across several families' checkpoints, including research
  releases)
- **BSD-style** variants

These are safe to recommend for public and commercial deployment without
further review, as long as the rest of the repo — datasets used, any bundled
third-party code — doesn't introduce its own restrictions.

## Bucket 2 — Usable, but with conditions worth surfacing to the user

Permissive for most practical purposes, including commercial use, but the
license text adds an acceptable-use policy, an attribution requirement, or a
scale-based condition. Flag these explicitly rather than quietly treating
them as equivalent to Bucket 1:

- **Gemma Terms of Use** (Google) — a broad commercial grant, but it
  incorporates a Prohibited Use Policy, and redistributing a modified model
  carries naming/notice requirements. This has changed between generations
  for at least one major vendor, so verify whether the specific generation
  you're citing still carries this rider rather than assuming it from the
  family name alone.
- **Llama Community License** (Meta) — commercial use is allowed, but it
  includes a monthly-active-users threshold clause and a naming/attribution
  requirement for derivatives; relevant for any LLaVA-NeXT or other model
  with a Llama backbone.
- **MiniCPM Model License** (OpenBMB) — generally commercial-friendly, but
  it has historically required registration/notification above certain
  commercial usage scales; confirm the current terms on the specific
  checkpoint.
- **OpenRAIL-family licenses** — generally permissive, with an embedded list
  of "restricted use cases" (no use for unlawful surveillance, for
  instance). The restrictions are usually narrow and compatible with
  typical industrial/enterprise vision analytics work, but they still need
  to be read and disclosed.
- **Qwen-specific size licenses** — most small/mid Qwen-VL sizes across its
  generations are Apache-2.0, but check each size and generation
  individually, including whatever the current generation turns out to be —
  some larger or older checkpoints in the Qwen lineage have used a custom
  Tongyi Qianwen license with its own restrictions.

For Bucket 2, still recommend the model if it's genuinely the best fit, but
state the condition plainly in the final recommendation so the user (or
their legal/compliance process) can confirm it's acceptable.

## Bucket 3 — Not usable for a public/commercial deployment without explicit confirmation

- **"Research only" / "non-commercial" / CC-BY-NC** style licenses.
- **Gated repos requiring per-user manual approval**, where the approval
  criteria are restrictive (limited to academic institutions, say).
- Any license whose acceptable-use terms directly conflict with the user's
  stated deployment — a no-surveillance clause on a model being considered
  for a surveillance-adjacent use case, for example.

**Determining surveillance-adjacency:** don't rely solely on whether the
user checked a "surveillance" box when answering the deployment-constraints
question — infer it from the task description itself (per SKILL.md Step 1's
data-sensitivity question). Treat a task as surveillance-adjacent by default
if it involves monitoring, identifying, or tracking people, their vehicles,
or their behavior in a public or private space, even if the user frames it
neutrally ("traffic monitoring," "foot-traffic analytics," "safety
compliance"). When in doubt, ask the user to confirm rather than silently
assuming either way.

Don't recommend a Bucket 3 model as the primary choice for a public or
commercial task. It can still be mentioned as an accuracy reference point —
"the research-only model scores highest on this benchmark, but isn't
licensed for your deployment; here's the best Bucket 1/2 alternative."

## Verification steps (always, not a one-time check)

1. Read the model card's `license` YAML field.
2. If `license: other`, follow `license_name`/`license_link` to the actual
   text.
3. Search the license text for "commercial", "research", "non-commercial",
   "prohibited use", "acceptable use policy", and any numeric threshold
   (users/revenue/requests) — these are the clauses most likely to change a
   model's bucket.
4. Re-check per model **size** within a family, not just per family — license
   terms sometimes differ between the small and large checkpoints of the same
   model line.
