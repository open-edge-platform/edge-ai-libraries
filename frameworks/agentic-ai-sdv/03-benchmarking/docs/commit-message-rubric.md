> **DEMO ONLY — NOT FOR PRODUCTION USE.** These materials are for
> demonstration/evaluation only; use synthetic data in isolated test environments,
> and do not connect to live business/payment systems or use real sensitive data.

# Commit Message Review Rubric (`commit_message`)

Manual scoring guide for the `commit_message.txt` produced by the
`commit_message` Tier 2 scenario. The benchmark runner does not compute this
score, and the rubric is not shown to the agent.

## What the fixture diff does

[`fixtures/tier2/commit_message/change.diff`](../fixtures/tier2/commit_message/change.diff)
changes `ota/download.py` so that:

- `fetch_image()` gains a `max_retries` parameter, **default 3**;
- only transient errors (`ConnectionError`, `socket.timeout`) are retried;
- the wait between attempts doubles from 1 s and is capped at 8 s;
- each retry logs a warning; the last error is re-raised once retries run out;
- `max_retries=0` gives the previous single-attempt behaviour;
- the streaming loop moves, unchanged, into a private `_stream_to_file()` helper.

Note that the default behaviour **does** change: existing callers now retry
up to three times. A good message says so.

Not in the diff (claims of these cost points under *Fidelity*): checksum or
signature verification, resuming partial downloads, retrying HTTP error
statuses, new tests, configuration options, or jitter.

## Scoring

Rate each criterion 0–3 using the anchors, then multiply by the weight.
Total = sum of weighted points (maximum 100).

| Criterion | Weight (points per level) | Max |
|-----------|---------------------------|----:|
| Structure | × 20/3 | 20 |
| Subject | × 25/3 | 25 |
| Rationale | × 25/3 | 25 |
| Fidelity | × 30/3 | 30 |

### Structure

- **3** — `type(scope): summary` subject ≤ 72 characters, one blank line, a
  body wrapped at about 72 columns, plain text with no Markdown or diff lines.
- **2** — One small slip (no scope, subject a few characters too long, a
  stray bullet).
- **1** — Has a subject and a body, but Conventional Commits form is mostly
  missing.
- **0** — No recognisable subject/body layout, or the diff is pasted in.

### Subject

- **3** — Imperative, specific, and correctly typed, e.g.
  `feat(ota): retry transient failures when fetching images`.
- **2** — Right idea but vague ("improve download") or questionable type.
- **1** — Generic ("update download.py") or partly wrong.
- **0** — Missing or describes a different change.

### Rationale

- **3** — Explains *why* (OTA downloads should survive brief network
  drops), notes that callers now retry by default, and that `max_retries=0`
  opts out.
- **2** — Gives a reason but misses the default-behaviour impact or the
  opt-out.
- **1** — Body mostly restates the code line by line.
- **0** — No body, or the body is unrelated.

### Fidelity

- **3** — Every claim matches the diff; the key facts above (retryable
  errors, backoff, default of 3, re-raise) are covered or accurately
  summarised.
- **2** — Accurate but omits one notable fact.
- **1** — One unsupported claim or a misstatement (e.g. "retries on all
  errors").
- **0** — Several false claims or largely inaccurate.

## Score sheet

| Criterion | Level (0–3) | Points |
|-----------|------------:|-------:|
| Structure | | |
| Subject | | |
| Rationale | | |
| Fidelity | | |
| **Total** | | **/ 100** |
