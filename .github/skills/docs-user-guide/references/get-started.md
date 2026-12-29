<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Get Started Page

Write a Get Started page that takes a new user from a clean machine to a working result. Every step must work when the user copies it.

This reference covers Get Started pages only. For `README.md`, see `readme.md`. Feature reference (all options, telemetry, security) goes in separate pages.

Follow `writing-style.md` for the text. The docs-folder rules in `SKILL.md` apply.

## Page rules

1. **One goal per page.** State the goal in the first sentence: "Install X and run Y." Link to a separate page for each extra goal. Add a link to the How It Works page for readers who want to learn first, before they install.
2. **Split by task.** Use one page for each task, for example requirements, install, run, uninstall. Make `get-started.md` a short entry page that links to them. If those pages do not exist, write one page with the sections in the page shape below. Do not create other files unless asked. Keep the main path and the Verify section on the page. Cover other cases in one or two lines each, and link to a page only if it exists. In your reply, list the pages you suggest for the rest (for example requirements, troubleshooting, model sources), and the headings that other pages link to.
3. **Prerequisites first.** List what the user needs before step 1: operating system, tools, hardware, network access, and permissions. Give a command that checks each item. Use a check that prints the version when the tool has one (`docker --version`). Link to the System Requirements page (see `system-requirements.md`) for the full hardware and software list.
4. **Numbered steps.** Use one numbered list for each procedure. Put one action in each step. Use at most 10 steps. If you need more, split the procedure into two pages. Do not write waiting as a step: put it in the result line. For a prompt or error that appears only sometimes, write a conditional step: "If the installer asks for..." or "If you see the error, run one fix, then repeat step N." This counts as one action.
5. **Command, then result.** After each command, say what the user sees when it works. Show a short output sample if the output is stable.
6. **Warnings first.** Put a warning before the step it applies to, not after. Warn about anything that deletes data, restarts a service, or needs `sudo`.
7. **Show the default path.** Show the commands for the common case. Use the smallest supported example for the first run (for example a small model). Put other cases (proxy, GPU, offline, other agents) under short headings after the main steps, or link to a separate page.
8. **Reference goes elsewhere.** Do not list every option, environment variable, or file path. Show the 3-5 options a new user changes and link to the reference page for the rest.
9. **Proxy-aware checks.** If users often work behind a proxy, make network checks use the proxy settings, or say where a check fails behind a proxy.
10. **One Verify section.** Finish the procedure with one section that has one command that proves it works, and the expected output. Then link to the next page.
11. **Troubleshoot by symptom.** Link to the Troubleshooting page (see `troubleshooting.md`). If you list a fix on the page, write the error text first, then the fix.

## Length

About 150 lines or fewer, with code blocks and output samples included. If the page grows past that, move the other cases to their own pages.

## Page shape

````markdown
<SPDX comment. Add the meta block only if the neighbouring pages have one.>

# Get Started

Install <product> and run <result> on <platform>. To learn how <product> works first, read [How It Works](<path>).

## Before You Start

- <requirement>, with a check command
- <requirement>, with a check command

For the full list, see [System Requirements](<path>).

## Install

> **Warning:** <What the next steps delete, restart, or change with `sudo`.>

1. <Action.>

   ```bash
   <command>
   ```

   <What the user sees.>

2. <Action.>

## Verify

<One command that proves it works, and the expected output.>

## Other Cases

<Short headings for proxy, GPU, offline, other options. Link out for detail.>

## Troubleshooting

- `<Error text>`: <one fix.>

## Next Steps

- [<Task page>](<path>): <one-line description>
- [Troubleshooting](<path>)
- <Related apps or external resources, if they help.>
````

## Before Finishing

- Run every command on a clean machine, or on the closest test setup. If you cannot run them, say so in your reply and list the commands you did not run. Do not write that the page is tested. Check the commands against the source instead: each command, flag, path, and environment variable must exist in the repository.
- Does each step have one action and one visible result?
- Does the text pass the checks in `writing-style.md`?
- Is reference detail (all options, all variables, long explanations) in the page? Move it to a reference page and link to it.
- Do all links resolve, and do they all stay inside the docs folder?
- Is the page in a `toctree`?
- Did you state anything you cannot check (times, sizes, versions)? Measure it or remove it.
