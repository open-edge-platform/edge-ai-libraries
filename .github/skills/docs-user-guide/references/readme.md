<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# README

Write a README a new developer can follow without rereading. It follows the Open Edge Platform README template.

This reference covers READMEs only. Architecture docs, user guides, and API references need a different structure.

## Rules

1. **Lead with what and why.** Start with 2-3 lines: what this is, who uses it, what problem it solves. Name the real products or teams that use it. Find this in the repo docs and code first. If the repo does not name the users or products, ask the user. Do not invent them.
2. **Keep to the template.** Use the headings and order in the shape below. Do not add other sections. Put anything beyond the basics in the docs folder and link to it.
3. **Short sentences, plain words.** Follow `writing-style.md`.
4. **Define terms once.** Explain any acronym or project-specific term the first time it appears.
5. **Example before explanation.** Show a working example, then say how it works.
6. **Bullets and small tables over paragraphs.** No paragraph longer than 3-4 lines.
7. **Cover the common path only.** Show the 3-5 options most people change. Link to a separate doc for the rest.
8. **No filler.** Skip marketing language, badges, long feature lists, and "comprehensive/robust/seamless" wording.
9. **Be honest about limits.** State known gaps and prerequisites up front.
10. **Show the product.** Add a screenshot, or an animated GIF, of the product in use if the project has one. Follow `screenshots.md`. Do not invent a file.

## Length

- About 100 lines or fewer. If you scroll more than five times to reach the end, there is too much. Move detail to the docs folder.
- Put deep detail (architecture, all options, troubleshooting, file layout, how to extend) in separate files and link to them.

## Shape

The README has four sections after the title, and a fifth that is optional. Use these headings, in this order, in Title Case.

1. **Title and overview.** The overview has no heading of its own. It says what the product is and what it is for. Add who should use it and the key features only if they help. A screenshot is recommended.
2. **Get Started.** Link to the pages that cover system requirements, installation, and running. Link to one page for each task (for example "Docker Compose Deployment" and "Helm Deployment"), not to a general "get started" section. If the project has no docs pages, give a short quick start here instead: 3-5 lines of commands and the expected output. If you show both, use the same commands and options as the Get Started page, so the two never conflict.
3. **How It Works.** One architecture diagram, if the product has parts that talk to each other. Then a short list of the components and a short description of how the product runs. Keep to the basic architecture. Link to the How It Works page for more. Some overlap with that page is fine. Do not restate the overview.
4. **Learn More.** Links to the entry points of each topic:
   - Release notes, when the page exists
   - The main usage guides, when they exist
   - The API reference, if there is one
   - Troubleshooting and support, if there is a page
5. **Notices** (optional). Third-party license notes, security notices, "Intended Use" text, and contribution thanks. Copy a standard "Intended Use" note from a sibling component. Do not write your own. If the repo has none, ask the user and leave the section out until they answer.

Only link to docs pages that exist. Do not paste detail from the linked pages into the README. If release notes or a usage guide does not exist, leave the link out and list it under "Suggested pages" in your reply.

## README Structure

````markdown
# Project Name

<What it is, and what it is for, in 2-3 lines. Name the real users or products. Add a screenshot or GIF if you have one. No heading here.>

## Get Started

- [System Requirements](<path>)
- [<Install task>](<path>)
- [<Run task>](<path>)

<No docs pages? Replace the links with a short quick start:>

```bash
<install command>
<run command>
```

Expected output: <what the user should see>

## How It Works

<One architecture diagram, then 3-6 lines on the components and how the product runs.>

![<What the diagram shows>](<path to the .drawio.svg file in _assets>)

<If the SVG is not exported yet, leave this image out and list the diagram under "To add" in your reply.>

See [How It Works](<path>) for the full description.

## Learn More

- [Release Notes](<path>)
- [<Usage guide>](<path>)
- [API Reference](<path>)
- [Troubleshooting](<path>)

## Notices

<Optional. Licenses, security notes, Intended Use, thanks.>
````

## Before Finishing

Check the draft:

- Can a new developer find the install and run pages, or run the quick start, without reading anything else?
- Does the text pass the checks in `writing-style.md`?
- Are the headings the ones in the shape above, in Title Case, with one H1 only?
- Is any section there "for completeness" only? Remove it or link out.
- Are Release Notes and a usage guide in Learn More, or listed under "Suggested pages" in your reply?
- Were any commands, paths, or links invented? Verify them against the project.
- Did you keep what only a maintainer knows (real users, design reasons, limits)? Ask the user if you do not know it. Do not invent it.
