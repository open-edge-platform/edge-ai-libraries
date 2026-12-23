---
name: docs-user-guide
description: "Use when you write, rewrite, review, or check documentation in any Open Edge Platform repo. Also use it when the user points at a docs folder, a docs/user-guide folder, one docs page, or a component README and asks to check, update, rewrite, fix, or apply the docs guide, for example 'check the docs/user-guide for consistency'. Finds the pages in the folder itself and does not ask which page to change. Covers README.md, index.md, Get Started and its child pages, System Requirements, How It Works (architecture, data flow, diagrams), how-to guides, the layout of API reference and release notes pages, Troubleshooting, and llms.txt for AI agents. Gives the shared writing style and one reference for each page type. Follows the Open Edge Platform Editor's Guide. Not for writing the content of release notes or changelogs, or the API details of a service."
license: Apache-2.0
---

<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Docs User Guide

Write documentation that a new developer can follow. Pick the page type, read its reference, and follow the shared rules below.

## When to use this skill

- The user asks you to write or rewrite a docs page or a README.
- The user asks you to check, review, update, fix, or apply the docs guide to a folder or a page that exists, for example "check the docs/user-guide for consistency" or "apply the docs guide to docs". Read `references/review-docs.md` first. Find the pages yourself. Do not ask which page to change. "Check" and "review" mean report only. "Update", "fix", "rewrite", and "apply" mean edit.
- The user names no page and no folder, and the request is about docs. Use the `docs/user-guide/` folder of the component you work in.

## Pick the page type

| You are writing | Read |
|---|---|
| Existing docs: a folder, several pages, or "check for consistency" | `references/review-docs.md` first, then the reference of each page |
| A component `README.md` | `references/readme.md` |
| The landing page `index.md` of the user guide | `references/index-page.md` |
| A Get Started page (`get-started.md` or a page under `get-started/`) | `references/get-started.md` |
| A page under `get-started/`: build, run, Helm, configuration, uninstall | `references/get-started-pages.md` and `references/get-started.md` |
| A how-to guide (a page under `how-to-guides/`) and its index `how-to-guides.md` | `references/how-to-guide.md` |
| An API reference page (`api-reference.md`) | `references/api-reference.md` |
| A System Requirements page | `references/system-requirements.md` |
| A How It Works page (`how-it-works.md`): architecture, parts, data flow | `references/how-it-works.md` and `references/diagrams.md` |
| A Troubleshooting page | `references/troubleshooting.md` |
| A release notes page (`release-notes.md`): layout only | `references/release-notes.md` |
| An `llms.txt` file (only for projects whose docs are published) | `references/llms-txt.md` |
| A screenshot on any page | `references/screenshots.md` |
| Any page, any text | `references/writing-style.md` (always) |

Read only the references for the page you write. If a request covers more than one page type, read each reference when you reach that page.

Out of scope: the content of release notes and changelogs. Use the `generate-release-notes` and `generate-changelog` skills for them. Other pages, such as developer guides and advanced guides, get the writing style and the docs-folder rules only.

## Shared rules

1. **Get the facts from the repo first.** Read the README, the docs pages, and the code. Use them for what the product is, what it does, and how to run it. Also read any agent or AI skill file the component ships (for example `.github/skills/<component>/SKILL.md`). It often holds tested commands and known failures. If the user says not to use the existing docs, use the code only: skip the README, the docs pages, and the component skills, and say so in your reply.
2. **Ask the user for what the repo does not say.** This includes real users or products, design reasons, known limits, and published URLs. Do not invent them. If you cannot ask, leave the item out and list it under "Open questions" in your reply.
3. **Verify before you write.** Every command, path, name, and link must exist in the project. If you cannot check one, say so in your reply. Do not write that a page is tested if you did not run it. In a page that you edit, leave a fact that you cannot check as it is, and list it under "Not verified". Do not add a new fact that you did not check.
4. **One topic for each page.** Put reference detail (all options, endpoints, variables) in a reference page and link to it. Do not copy it.
5. **Use the project's own terms.** Pick one name for each thing and use it in every page.
6. **Follow `references/writing-style.md`.** It applies to every page type.
7. **Take facts from the code.** For an installer or service, check these in the source: ports, defaults, and environment variables; container, service, and path names; prerequisites (`command -v`, `sudo`, package managers); the order of the install steps; and the exact output and error strings. Quote strings as the code prints them.

## Rules for pages in the docs folder

These apply to `index.md`, Get Started, System Requirements, How It Works, Troubleshooting, and release notes pages, and to any page that the docs site publishes. They do not apply to `README.md` or `llms.txt`.

- **Links:** link only to pages inside the docs folder. Do not link to `README.md` or to source files. A link outside the docs folder breaks on the published site. Use a full URL if you must point to the repository.
- **Navigation:** add each new page to the `toctree` of its parent page, with the `:hidden:` option so the page does not show a list of child pages. Without the `toctree` entry, the site build warns and the page is missing from the navigation. If a page already shows a list of its child pages, keep the list and add the links that are missing. Do not add such a list to a page that has none. If the output folder is not part of the site build (for example a review or test folder), skip the `toctree` and anchor checks. Still link only to pages inside that folder.
- **Place:** the published pages of a component are in `docs/user-guide/`, and the parent page is `docs/user-guide/index.md`. Put images and other assets in an `_assets` folder next to `index.md`. The menu order is: Get Started (System Requirements as a child), How It Works, other guides, Troubleshooting, Release Notes.
- **Header:** always keep the SPDX license comment, because the repository requires it on every file. Add it to a page that you edit and that has none. In a folder that you review, add it to every page that has none. Add the `meta` description and keywords block only if the neighbouring pages have one.
- **Anchors:** when you rewrite or edit an existing page, search the repository for links to its headings (`get-started.md#section`) and for text that names them, such as component skills, scripts, and other pages. Keep those headings, even if they are not in Title Case, or list the references that now break in your reply.

## Before finishing

- Did you read the reference for this page type and follow its checklist?
- Do all commands, paths, and links resolve?
- Did you invent a user, product, URL, number, or limit? Remove it or ask the user.
- Do the docs-folder rules apply? If so, is the page in a `toctree` and are all links inside the docs folder?
- Does the page have one H1, Title Case headings, and no skipped heading level? A heading that other pages or scripts name is the exception.
- Did you use draw.io for diagrams and not Mermaid?
- When you reviewed a folder: did you check every page in it, and does the reply have one row for each page?

## Final reply

End with a short reply that has these parts. Leave out a part that is empty.

- **Files:** the files you created or changed, with their paths.
- **Sources:** what you used, and what you did not use if the user asked you to skip it.
- **Not run:** the commands you did not run, so nothing is claimed as tested.
- **Not verified:** numbers, versions, sizes, or times you could not check.
- **To add:** diagrams to export in draw.io and screenshots to take, with the file name for each.
- **Open questions:** what only a maintainer knows (real users, "Intended Use" text, published URLs).
- **Suggested pages:** pages you suggest for content you left out, and headings that other pages link to.
