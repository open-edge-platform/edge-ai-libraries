<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Review Existing Docs

Check or update docs that already exist. Use this when the user names a folder or a page, or asks to check, update, rewrite, or apply the docs guide, for example "check the docs/user-guide for consistency".

Find the pages yourself. Do not ask which page to change. Ask only for facts that the repo does not hold (see shared rule 2 in `SKILL.md`).

## Find the pages

1. **Find the target.** Use the path the user gave, and only that folder. List docs files outside it, such as `docs/*.md` when the user names `docs/user-guide/`, under "Not reviewed" in your reply. If the user gave no path, use the `docs/user-guide/` folder of the component you work in, then its `README.md`. If the component has no `docs/user-guide/` folder, use `docs/`.
2. **List the files.** List every `*.md` file under the target, including subfolders. Skip `_assets` and generated files. Add the component `README.md` and any `llms.txt`.
3. **Read `index.md` first.** Its `toctree` shows the pages in the menu and their order.
4. **Sort each page by file name, then by content.** If a page matches more than one row, use the row with the most specific file name. Only the top-level `index.md` of the guide is the landing page. An `index.md` in a subfolder, such as a sample app folder, is "Other".

| File or folder | Page type | Read |
|---|---|---|
| `README.md` | README | `readme.md` |
| `index.md` | Landing page | `index-page.md` |
| `get-started.md` | Get Started | `get-started.md` |
| `get-started/` pages other than `system-requirements.md` | Get Started child | `get-started-pages.md` |
| `system-requirements.md` | System Requirements | `system-requirements.md` |
| `how-it-works.md` | How It Works | `how-it-works.md`, `diagrams.md` |
| `troubleshooting.md` | Troubleshooting | `troubleshooting.md` |
| `api-reference.md` | API reference | `api-reference.md` |
| `how-to-guides.md` and pages under `how-to-guides/` | How-to guide | `how-to-guide.md` |
| `release-notes.md`, `release-notes/` | Release notes | `release-notes.md` |
| `llms.txt` | llms.txt | `llms-txt.md` |
| Any other page (developer guide, advanced guide, sample apps) | Other | `writing-style.md` and the docs-folder rules in `SKILL.md` only |

If a page does not match a type, treat it as "Other". Do not force it into a page shape.

## Check each page

1. Read the reference for the page type.
2. Compare the page with the page rules, the page shape, and the checklist in that reference. Also check that the page has the SPDX header.
3. Note each gap with the heading or line it is on. A missing SPDX header is a gap.

Then check the folder as a whole:

- Every page is in the `toctree` of its parent page, and the menu order follows `SKILL.md`.
- Links stay inside the docs folder, and no link points to a heading that no longer exists.
- Each thing has one name on every page. Commands, ports, and versions are the same on every page.
- Pages that the type list expects are missing. List them under "Suggested pages". Do not create them unless the user asks.
- A fact that two pages state in different ways. Check the code to find which page is right, and list the pair in your reply.

## Make the changes

- **Check only.** The verbs "check" and "review" mean report only. If the user uses one of them, or says not to change files, report the gaps and do not edit. Say in your reply that you did not edit, and ask if the user wants the fixes. List facts that you cannot check under "Not verified".
- **Edit.** The verbs "update", "fix", "rewrite", and "apply", and a request such as "check and fix", mean edit. If the verb is not clear, edit. Add the SPDX header to every page of the folder that has none.
- **Otherwise, edit in place.** Fix the gaps. Keep content that is correct, and keep facts you cannot check. Do not delete a section only because the page shape does not list it. Move reference detail to the page that holds it if that page exists. If it does not exist, keep the text and list the page under "Suggested pages".
- **Moving text.** Move only reference detail, such as endpoint tables, response samples, and option lists. Keep the commands, settings, and warnings that the task of the page needs, even if another page also lists them. Remove text from a page only if the other page already holds every fact in it. If a fact is missing there, add it to that page first. Replace the removed text with a link to the heading, for example `[Cancel a Job](./api-reference.md#cancel-a-job)`. Do not link to the top of a long page. Before you finish, search the folder for each setting name and command that you removed, and check that it still appears where a user needs it.
- **Rewrite only when asked.** For "rewrite", follow the page rules in full. For "update" or "fix", change only what the checklist flags.
- **Keep headings that other pages link to.** See the anchor rule in `SKILL.md`. This includes headings that scripts and component skills name.
- **Do not change facts you did not verify.** Versions, dates, release content, ports, and numbers stay as they are unless you check them against the code. List them under "Not verified" in your reply.
- **Keep the line endings.** A file keeps its line endings (CRLF or LF). Do not convert a whole file. Check a file with mixed endings before a multi-line edit.

## Reply

Use the final reply in `SKILL.md`. Add a short table with one row for each page: the page, its type, the gaps found, and whether you changed it. Add a "Not reviewed" line for files that you left out of scope.
