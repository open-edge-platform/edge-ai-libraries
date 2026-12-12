---
name: get-started-docs
description: "Use when writing or rewriting a Get Started page (get-started.md or a task page under get-started/) for a component, microservice, sample app, or installer. Gives a numbered install-and-run procedure in Simplified Technical English. Not for README.md files, architecture docs, API references, or feature reference pages."
license: Apache-2.0
---

<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Get Started Docs

Write a Get Started page that takes a new user from a clean machine to a working result. Every step must work when the user copies it.

This skill covers Get Started pages only. For `README.md`, use the `plain-docs` skill. Feature reference (all options, telemetry, security) goes in separate pages.

## Page rules

1. **One goal per page.** State the goal in the first sentence: "Install X and run Y." Link to a separate page for each extra goal.
2. **Split by task.** Use one page for each task, for example requirements, install, run, uninstall. Make `get-started.md` a short entry page that links to them. If those pages do not exist, write one page with the sections in the page shape below. Do not create other files unless asked. In your reply, list the pages you suggest.
3. **Prerequisites first.** List what the user needs before step 1: operating system, tools, hardware, network access, and permissions. Give a command that checks each item. Use a check that prints the version when the tool has one (`docker --version`).
4. **Numbered steps.** Use one numbered list for each procedure. Put one action in each step. Use at most 10 steps. If you need more, split the procedure into two pages. Do not write waiting as a step: put it in the result line. For a prompt that appears only sometimes, start the step with "If the installer asks for...".
5. **Command, then result.** After each command, say what the user sees when it works. Show a short output sample if the output is stable.
6. **Warnings first.** Put a warning before the step it applies to, not after. Warn about anything that deletes data, restarts a service, or needs `sudo`.
7. **Show the default path.** Show the commands for the common case. Use the smallest supported example for the first run (for example a small model). Put other cases (proxy, GPU, offline, other agents) under short headings after the main steps, or link to a separate page.
8. **Reference goes elsewhere.** Do not list every option, environment variable, or file path. Show the 3-5 options a new user changes and link to the reference page for the rest.
9. **Proxy-aware checks.** If users often work behind a proxy, make network checks use the proxy settings, or say where a check fails behind a proxy.
10. **One Verify section.** Finish the procedure with one section that has one command that proves it works, and the expected output. Then link to the next page.
11. **Troubleshoot by symptom.** Link to a troubleshooting page. If you list a fix on the page, write the error text first, then the fix.

## Docs site rules

- **Links:** link only to pages inside the docs folder. Do not link to `README.md` or to source files. A link outside the docs folder breaks on the published site. Use a full URL if you must point to the repository.
- **Navigation:** add each new page to the `toctree` of its parent page, or the site build warns and the page is missing from the navigation.
- **Header:** keep the header the neighbouring pages use (license comment, and the `meta` description and keywords block if they have one).
- **Anchors:** when you rewrite an existing page, search the repository for links to its headings (`get-started.md#section`). Keep those headings, or list the links that now break in your reply.
- **Length:** about 150 lines or fewer. If the page grows past that, move the other cases to their own pages.

## Writing style

Based on a subset of [ASD-STE100](https://www.asd-ste100.org/) (Simplified Technical English). This is not strict STE: its dictionary has no software terms, so use the terms the project already uses.

- **Instruction steps:** 20 words or fewer. **Descriptive sentences:** 25 words or fewer. **Paragraphs:** 6 sentences or fewer, one topic each.
- **Start each step with a verb in the command form:** "Run `./install.sh`." "Open the file."
- **One action in each step.** Write "Open the file. Add the line." as two steps.
- **Active voice.** Write "The installer starts the service", not "The service is started".
- **Simple verbs.** Use "use", not "leverage"; "make", not "instantiate"; "start", not "orchestrate".
- **One word for one meaning.** Use one name for each thing across all pages (for example "model server", not "model server" and "inference backend").
- **Short noun groups.** Use 3 nouns or fewer in a row.
- **Keep articles.** Write "Open the file", not "Open file".
- **Simple verb forms.** Use the command form, simple present, simple past, and simple future. Avoid "has been run" and "is running". Use an "-ing" word only as a name, for example "the logging service".
- **Common words.** Write "use", not "utilize"; "near", not "in close proximity"; "allow", not "enable" when you can. Do not use words such as "advertise", "reachable", "wired", or "rejects" when a simple word works ("show", "can connect", "set up", "refuses").
- **Warnings:** start a warning with a command or a condition: "Do not remove the volume. The command deletes your data."
- **No idioms and no jokes.** Write "Wait until the command ends", not "Give it a minute".
- **Tell the user what will happen.** Write "The command takes about 5 minutes and downloads 2 GB", not "This may take some time". Only state numbers you measured. If you did not measure, write "The download is large."

## Page shape

````markdown
<license comment and meta header, as in the neighbouring pages>

# Get Started

Install <product> and run <result> on <platform>.

## Before You Start

- <requirement>, with a check command
- <requirement>, with a check command

## Install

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

## Next Steps

- [<Task page>](<path>): <one-line description>
- [Troubleshooting](<path>)
````

## Before Finishing

- Run every command on a clean machine, or on the closest test setup. If you cannot run them, say so in your reply and list the commands you did not run. Do not write that the page is tested.
- Does each step have one action and one visible result?
- Is any step longer than 20 words, any description longer than 25 words, or any sentence in passive voice? Rewrite it.
- Does the same thing have two names? Pick one.
- Is reference detail (all options, all variables, long explanations) in the page? Move it to a reference page and link to it.
- Do all links resolve, and do they all stay inside the docs folder?
- Is the page in a `toctree`?
- Did you state anything you cannot check (times, sizes, versions)? Measure it or remove it.
