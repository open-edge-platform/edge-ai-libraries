<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Release Notes Page

Check or fix the layout of a `release-notes.md` page. This reference covers layout only. It does not cover what a release contains.

To write the content of a new version, use the `generate-release-notes` skill. It reads the git history. Do not write release content from memory.

Follow `writing-style.md` for new text. The docs-folder rules in `SKILL.md` apply.

## Page rules

1. **Title.** Write `# Release Notes: <product name>`.
2. **Newest first.** Put the newest version at the top. Write each version as `## Version X.Y`, followed by its release date line. Use the date line the page already has. If the page has none, use the template of the `generate-release-notes` skill.
3. **Summary.** Start each version with one sentence that names the main changes in bold.
4. **Groups.** Use the bold groups **New**, **Improved**, **Fixed**, and **Deprecated**. Leave out a group that is empty. Write each item as a bullet with a bold title, a colon, and a description.
5. **Archive.** Move the versions of older years to `release-notes/release-notes-<year>.md`. Link them from the end of the page with a hidden `toctree`. Copy the directive form that the neighbouring pages use.
6. **Place.** The page is the last entry in the `toctree` of `index.md`, written as `Release Notes <release-notes>`.
7. **History stays.** Do not change versions, dates, or what a past release changed. Apply the length and word rules of `writing-style.md` only to text that you add.

## Check before finishing

- Is there one H1 in the form `Release Notes: <product name>`?
- Are the versions newest first, each with a date line?
- Does each item have a bold title and a description?
- Did you change a version, a date, or the content of a past release? Undo it.
- Is the page in the `toctree` of `index.md`, as the last entry?
