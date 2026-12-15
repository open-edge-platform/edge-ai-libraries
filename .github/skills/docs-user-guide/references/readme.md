<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# README

Write a README a new developer can follow without rereading.

This reference covers READMEs only. Architecture docs, user guides, and API references need a different structure.

## Rules

1. **Lead with what and why.** Start with 2-3 lines: what this is, who uses it, what problem it solves. Name the real products or teams that use it. Find this in the repo docs and code first. If the repo does not name the users or products, ask the user. Do not invent them.
2. **Quick start first.** Give copy-paste commands and the expected output before any explanation. For a larger project with a Get Started doc, link to it near the top instead of copying it. If you also show a short quick start, use the same default path as the Get Started page (same commands, same options), so the two never conflict.
3. **Short sentences, plain words.** Follow `writing-style.md`.
4. **Define terms once.** Explain any acronym or project-specific term the first time it appears.
5. **Example before explanation.** Show a working example, then say how it works.
6. **One idea per section.** Use short headings that say what the reader will do ("Install", "Run a test").
7. **Bullets and small tables over paragraphs.** No paragraph longer than 3-4 lines.
8. **Cover the common path only.** Show the 3-5 options most people change. Link to a separate doc for the rest.
9. **No filler.** Skip marketing language, badges, long feature lists, and "comprehensive/robust/seamless" wording.
10. **Be honest about limits.** State known gaps and prerequisites up front.

## Length

- README: about 100 lines or fewer.
- Put deep detail (architecture, all config options, troubleshooting) in separate files and link to them.

## Pick a README shape

- **Small project or library:** use the quick-start structure below.
- **Larger framework or installer with a docs folder:** make the README a landing page. Use this shape:
  1. What it is, and which real products use it. Add a 3-5 line quick start after it if the component has a short install path. Link to the Get Started page for the rest.
  2. One short section per capability (for example install, routing, security, observability). Each has a 3-6 line summary and a link to the full doc. If the doc for a capability does not exist, use a "Common tasks" table (task, command) instead of a section.
  3. A supported-options table where it helps (for example agent, source, package). Add a settings table (setting, default, what it does) for the 3-5 options most people change.
  4. A "Documentation" list: one link per doc, each with a one-line description of who it is for.
  5. An annotated file layout, with a short comment on each file.
  6. "Design notes": why it is built this way, in 5-8 lines.
  7. "Extending": what to change to add something, and what is out of scope. Name the files and functions you checked in the code. Do not give general advice.
  8. "Intended Use": only if the repo has a standard note. Copy it from the README of a sibling component. Do not write your own. If you find none, ask the user, and leave the section out until they answer.
- Keep the landing page to about 100 lines. If it is longer, cut in this order: file layout (top-level entries only), design notes, extending. Do not cut part 1 or the Documentation list.
- Link to the docs pages that exist in the docs folder (user guide, known limitations, uninstall, security). Do not list a page that does not exist.
- Do not paste detail from the linked docs into the README.

## Quick-start README structure

````markdown
# Project name

One or two lines: what it is and why it exists.

## Quick start

```bash
<install command>
<run command>
```

Expected output: <what the user should see>

## Common tasks

- Task 1: <command>
- Task 2: <command>

## Configuration

| Setting | Default | What it does |
|---------|---------|--------------|

## More docs

- [Architecture](docs/architecture.md)
- [Troubleshooting](docs/troubleshooting.md)
````

## Before Finishing

Check the draft:

- Can a new developer run the quick start without reading anything else?
- Does the text pass the checks in `writing-style.md`?
- Is any section there "for completeness" only? Remove it or link out.
- Does every command have a note on what it does or what to expect?
- Were any commands or paths invented? Verify them against the project.
- Did you keep what only a maintainer knows (real users, design reasons, limits)? Ask the user if you do not know it. Do not invent it.
