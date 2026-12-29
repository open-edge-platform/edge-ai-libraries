<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Index Page

Write the `index.md` landing page of a component user guide. It is the first page of the component on the docs site. Its `toctree` builds the menu.

Follow `writing-style.md` for the text. The docs-folder rules in `SKILL.md` apply.

## Page rules

1. **Title.** Use the product name as the one H1. Do not write "Overview" or "Index".
2. **Overview.** Write 1-3 short paragraphs: what the product is, who uses it, and what problem it solves. Take the facts from the README. Do not copy its install steps or its links.
3. **No detail here.** Put architecture detail on the How It Works page, install steps on the Get Started page, and options on a reference page. Link to them. If the page already has a short Architecture section, keep it.
4. **Cards.** Add a grid of cards only when the product has several sample apps or guides, and the neighbouring `index.md` pages use cards. Link each card to a page inside the docs folder.
5. **One `toctree`.** Use one hidden `toctree` that lists every page of the folder once, in this order: Get Started, How It Works, other guides, sample app pages, API reference, Troubleshooting, Release Notes. Write paths without the `.md` extension, unless the pages of the folder already write them with it. In that case, keep that form on every page of the folder, so that the form is the same everywhere. Write the release notes entry as `Release Notes <release-notes>`.
6. **Directive form.** Copy the form that the neighbouring `index.md` pages use. The directives are often inside an HTML comment (`<!--hide_directive ... hide_directive-->`) so that they do not show on GitHub.
7. **Links.** Link only to pages inside the docs folder.

## Page shape

````markdown
<SPDX comment. Add the meta block only if the neighbouring pages have one.>

# <Product Name>

<What it is, who uses it, and what problem it solves, in 1-3 short paragraphs.>

<!--hide_directive
:::{toctree}
:hidden:

get-started
how-it-works
<other guides>
troubleshooting
Release Notes <release-notes>
:::
hide_directive-->
````

## Check before finishing

- Is there one H1 with the product name?
- Is there any install step, option list, or architecture detail? Move it and link to it.
- Does the `toctree` list every page of the folder once, in the menu order of `SKILL.md`?
- Does every `toctree` entry point to a page that exists?
- Does the directive form match the neighbouring pages?
