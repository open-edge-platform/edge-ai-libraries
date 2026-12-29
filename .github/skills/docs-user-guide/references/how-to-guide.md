<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# How-To Guide Page

Write or check one how-to guide. A how-to guide teaches one task that a user does after the product runs. It lives in the `how-to-guides/` folder of the user guide. The `how-to-guides.md` page next to that folder is the index.

Follow `writing-style.md` for the text. The docs-folder rules in `SKILL.md` apply. For a procedure that installs or runs the product, use `get-started.md` instead.

## Page rules

1. **One task.** Name the task in the title: "Autostart Pipelines", "Configure Alerts". Start with a verb when you can. Use a second guide for a second task. Do not rename a title that other pages name. Suggest the new title in your reply instead.
2. **Goal first.** The first sentence says what the user can do after the guide. Do not repeat what the product is.
3. **Before You Start.** List what the guide needs: the product running, a file, a setting, or another guide. Link to the Get Started page for the install.
4. **Numbered steps.** Use the rules for steps in `get-started.md`: one action in each step, a result after each command, and a warning before a risky step. If the guide has two methods or two modes of one task, use an H3 for each under "Steps".
5. **Show the result.** End with a short "Verify" section: one command or one screen that proves the task worked.
6. **Reference goes elsewhere.** Show the 3-5 settings that the task needs. Link to a reference page for the rest.
7. **Length.** Keep the guide to about 150 lines. Split a long guide into two tasks. When you review a guide that is longer, list the split under "Suggested pages". Do not create the pages unless the user asks.
8. **Link from the index.** Add the guide to the `toctree` of `how-to-guides.md`. If that page shows a list of links, add the guide to the list also. Use the H1 of each guide as the link text, and use the order of the `toctree`.
9. **A guide that does not fit.** Some pages are reference or concept pages, for example a certificate guide or a template list. Do not force them into the shape. Apply `writing-style.md` and the docs-folder rules only, and say in your reply that the page does not fit the how-to shape.

## Page shape

````markdown
<SPDX comment. Add the meta block only if the neighbouring pages have one.>

# <Task Name>

<What the user can do after this guide.>

## Before You Start

- <Requirement>
- <Link to the Get Started page>

## Steps

1. <Action.>

   ```bash
   <command>
   ```

   <What the user sees.>

2. <Action.>

## Verify

<One command or screen that proves it worked.>

## Related Guides

- [<Guide>](<path>)
````

## Check before finishing

- Does the guide teach one task?
- Does each step have one action and one visible result?
- Does the guide end with a way to check the result?
- Is the guide in the `toctree` of `how-to-guides.md`?
- Does every command, path, and setting exist in the code or the configuration?
