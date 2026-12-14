---
name: plain-docs
description: "Use when writing or rewriting a README.md for a component, library, or installer. Keeps it short, plain, and task-focused, with a quick start and links to deeper docs. Not for architecture docs, user guides, or API references."
license: Apache-2.0
---

<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Plain Docs

Write a README a new developer can follow without rereading.

This skill covers READMEs only. Architecture docs, user guides, and API references need a different structure.

## Rules

1. **Lead with what and why.** Start with 2-3 lines: what this is, who uses it, what problem it solves. Name the real products or teams that use it. Find this in the repo docs and code first. If the repo does not name the users or products, ask the user. Do not invent them.
2. **Quick start first.** Give copy-paste commands and the expected output before any explanation. For a larger project with a Get Started doc, link to it near the top instead of copying it.
3. **Short sentences, plain words.** Follow the writing style below.
4. **Define terms once.** Explain any acronym or project-specific term the first time it appears.
5. **Example before explanation.** Show a working example, then say how it works.
6. **One idea per section.** Use short headings that say what the reader will do ("Install", "Run a test").
7. **Bullets and small tables over paragraphs.** No paragraph longer than 3-4 lines.
8. **Cover the common path only.** Show the 3-5 options most people change. Link to a separate doc for the rest.
9. **No filler.** Skip marketing language, badges, long feature lists, and "comprehensive/robust/seamless" wording.
10. **Be honest about limits.** State known gaps and prerequisites up front.

## Writing style

Based on a subset of [ASD-STE100](https://www.asd-ste100.org/) (Simplified Technical English). This is not strict STE: its dictionary has no software terms such as "container" or "endpoint", so use the terms the project already uses.

- **Sentence length:** 25 words or fewer in descriptions. Instructions (steps): 20 words or fewer.
- **Paragraph length:** 6 sentences or fewer, and one topic for each paragraph.
- **One instruction per sentence.** Write steps as commands: "Run `make build`."
- **Active voice.** Write "The service reads the file", not "The file is read by the service".
- **Simple verbs.** Use "use", not "leverage"; "make", not "instantiate"; "start", not "orchestrate".
- **One word for one meaning.** Pick one term for each concept and use it everywhere. Do not switch between "container" and "image" for the same thing.
- **Short noun groups.** Use 3 nouns or fewer in a row. Write "settings for the model server", not "model server configuration settings file".
- **No idioms or figures of speech.** Write "works with", not "plays nicely with".
- **Keep articles.** Write "Open the file", not "Open file".
- **Simple verb forms.** Use the command form, simple present, simple past, and simple future. Avoid "has been run" and "is running". Use an "-ing" word only as a name, for example "the logging service".
- **Common words.** Write "use", not "utilize"; "start", not "initiate"; "near", not "in close proximity".

## Length

- README: about 100 lines or fewer.
- Put deep detail (architecture, all config options, troubleshooting) in separate files and link to them.

## Pick a README shape

- **Small project or library:** use the quick-start structure below.
- **Larger framework or installer with a docs folder:** make the README a landing page. For a worked example, see `frameworks/agent-harness-install/README.md`. Use this shape:
  1. What it is, and which real products use it.
  2. One short section per capability (for example install, routing, security, observability). Each has a 3-6 line summary and a link to the full doc.
  3. A supported-options table where it helps (for example agent, source, package).
  4. A "Documentation" list: one link per doc, each with a one-line description of who it is for.
  5. An annotated file layout, with a short comment on each file.
  6. "Design notes": why it is built this way, in 5-8 lines.
  7. "Extending": what to change to add something, and what is out of scope.
  8. "Intended Use": a plain note on limits, such as demo-only or no built-in authentication.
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
- Is any description longer than 25 words, or any step longer than 20 words? Split it.
- Is any step more than one instruction, or in passive voice? Rewrite it as one command.
- Does the same concept have two names? Pick one.
- Is any section there "for completeness" only? Remove it or link out.
- Does every command have a note on what it does or what to expect?
- Were any commands or paths invented? Verify them against the project.
- Did you keep what only a maintainer knows (real users, design reasons, limits)? Ask the user if you do not know it. Do not invent it.
