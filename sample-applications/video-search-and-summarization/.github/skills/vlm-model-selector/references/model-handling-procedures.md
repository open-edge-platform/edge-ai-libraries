<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Model Handling Procedures (conditional sub-procedures for `vlm-model-selector`)

These two procedures only come into play during Step 5's model-card review, and most candidates will need neither. When one does apply, follow it in full — don't compress or skip steps.

Both procedures assume you actually download and convert candidates through the
**model-download microservice** (`microservices/model-download`) rather than a
one-off `huggingface-cli`/`optimum-cli` invocation. Its `model-download-user`
skill (`microservices/model-download/.github/skills/model-download-user/SKILL.md`)
is the authority on request schemas, service setup, token encoding, and
troubleshooting — read it when you need those mechanics. What follows here is
only the consent and safety layer on top of that: the parts model-download's
own skill doesn't (and shouldn't need to) cover.

## Handling a gated candidate (access-request wall)

Some Hub models (several MiniCPM-V and Llama-derived VLM checkpoints, for instance) sit behind a gate: the repo page shows an access-request wall, and downloads return 401/403 until the user's own Hugging Face account has accepted the terms. You can read the public parts of the page — license summary, capability description — but you **can't accept the gate on the user's behalf**; only the user's own account can agree to it. A Hugging Face access token is a secret in either form model-download accepts it (plain text or base64): never ask for its value in a chat question, and never type or relay one into a terminal, request body, or MCP tool call yourself.

1. Tell the user the candidate is gated, summarize what the gate actually asks for from the model page (contact-info sharing, an academic-use affirmation, a commercial-registration step, whatever it is), and link to the model page so they can read the real terms themselves.
2. Ask a plain yes/no question — never one requesting a secret value, raw or encoded — about whether they already have access to this model on their Hugging Face account and have a token available. Confirm *that* a token exists, never *what* it is.
3. If they haven't accepted the gate yet: give them the exact model URL and ask them to log in to huggingface.co with their own account and click "Agree and access repository" there. Don't attempt this for them.
4. If they don't have a token set up: tell them to create a **Read**-scope token at https://huggingface.co/settings/tokens. From there, let the user feed it to model-download themselves, choosing whichever of its two documented paths fits (service-level `HUGGINGFACEHUB_API_TOKEN` for a persistent setup, or a per-request base64-encoded `override_credentials.HF_TOKEN` for a one-off job — see the `model-download-user` skill for the encoding rule and exactly which requests accept it). Either way, the user enters the value directly into their own shell or request; don't ask them to hand it to you first, and don't relay it into a command or tool call on their behalf.
5. Once the user confirms the token is in place, verify *presence only*, never the value — submit the job through model-download and read back the job status, or confirm the relevant environment variable is set, rather than asking the user to recite the token.
6. If the user declines or can't get access, drop the candidate (handle it the same way as a Bucket 3 license in `license-taxonomy.md`) and move on to the next-best candidate instead of blocking the whole recommendation on it.

## Handling a model that requires custom code (`trust_remote_code`)

Some Hub checkpoints ship a custom `modeling_*.py`/`configuration_*.py` file and only load with `trust_remote_code=True`. That setting executes arbitrary Python from the selected Hub repository locally, with whatever permissions and credentials are available in that environment — it's a code-execution decision, not a compute-fit or license decision. A candidate passing its license and architecture-compatibility checks **never** establishes that its code is safe to run, so never treat it as on by default.

**Know what model-download actually does before promising the user a toggle.**
When you convert a `type: "vlm"` candidate through model-download's `openvino`
hub, its VLM export path runs with remote code trusted unconditionally — there
is no request parameter that turns this off, and the `model-download-user`
skill doesn't document this because it isn't a configurable choice at the API
level. So for a VLM candidate, the approval gate below isn't "add a flag" —
it's "decide whether to submit that conversion job to model-download at all."

1. Default to treating every candidate as **not yet approved** for custom code. Try a plain download/feasibility check through model-download first (its `huggingface` hub, not a conversion); if that fails only because the architecture needs custom code, move to step 2 rather than reaching for a flag yourself.
2. If custom code looks required (check the error output and the model card for a `trust_remote_code` mention), stop and don't submit a conversion job yet. Tell the user: name the exact repo, identify the exact commit SHA you'd want to run (never a floating `main`/branch pointer that can change later), and describe what the custom code file(s) do if that's visible from the repo.
3. Only proceed after the user explicitly approves running that specific pinned commit's code. Never submit the job silently, or just because it's the only way to make the conversion succeed — if the user doesn't approve, drop the candidate (or keep it only as a Plausible/Unknown-tier option with compute-fit explicitly marked unverified) and move on to the next-best candidate instead of blocking the whole recommendation on it.
4. When the user does approve, pin the commit through model-download's documented `revision` field on the `huggingface` hub's request body (see `plugins-guide.md`) — don't append `@<commit-sha>` to the model name instead. Neither `optimum-cli` nor model-download's OpenVINO converter splits a trailing `@<sha>` off the model ID; both treat the whole string as one (nonexistent) model name and simply fail to find it. Use the `huggingface` hub with `revision` set to fetch and confirm the exact approved snapshot first, then submit the `openvino`/VLM conversion for that same model — and tell the user the conversion step re-resolves the model by name at run time, so if the Hub's default branch moves after approval, they should re-check before trusting a later conversion run against the same request.
