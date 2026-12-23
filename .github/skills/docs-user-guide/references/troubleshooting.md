<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Troubleshooting Page

Write a Troubleshooting page that holds the known issues and the support information for a product.

Follow `writing-style.md` for the text. The docs-folder rules in `SKILL.md` apply.

## Page rules

1. **Title.** Always use the title "Troubleshooting".
2. **Place.** Put the page at the end of the component menu, just before Release Notes.
3. **Sections.** Put all known issues, limitations, and support information on this page, each in its own section.
4. **By symptom.** For each problem, write the error text first, then the cause if you know it, then one fix. Take the error text from the code or from a run. Do not invent it. If a problem has no error text (for example a silent failure), name the symptom the user sees instead of an error.
5. **Fixed text.** End the page with this text, with working links:

   > If you encounter any problems with the application not addressed here, check the [GitHub Issues](<URL of the issues board>) board. Feel free to file new tickets there. To contribute, see [CONTRIBUTE.md](<URL>).

   Use the real URL of the repository issues board and of `CONTRIBUTE.md`. Use full URLs, because the docs site cannot link to a file outside the docs folder. If the repository has no `CONTRIBUTE.md`, link its `CONTRIBUTING.md` instead. If it has neither, leave out that sentence.

## Page shape

````markdown
<SPDX comment. Add the meta block only if the neighbouring pages have one.>

# Troubleshooting

## Known Issues

### <Short symptom>

`<Error text>`

<Cause, if known.> <One fix.>

## Limitations

- <What the product does not do.>

## Support

If you encounter any problems with the application not addressed here, check the [GitHub Issues](<URL>) board. Feel free to file new tickets there. To contribute, see [CONTRIBUTE.md](<URL>).
````

## Check before finishing

- Is the error text copied from the code or from a run?
- Does each problem have one fix, not a list of guesses?
- Do the two links in the fixed text work?
- Is the page in a `toctree`, just before Release Notes?
