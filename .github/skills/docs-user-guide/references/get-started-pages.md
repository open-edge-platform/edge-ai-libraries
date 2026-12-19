<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Get Started Child Pages

Write or check a page under the `get-started/` folder. `get-started.md` is the entry page. It links to these pages. Use one page for each task.

Follow `get-started.md` for the page rules and for the steps. Follow `writing-style.md` for the text. The docs-folder rules in `SKILL.md` apply.

## Pages that recur

| File | Task | Typical headings (keep the ones the page has) |
|---|---|---|
| `system-requirements.md` | The hardware and software the product needs | See the System Requirements reference |
| `build-from-source.md` | Build the image or the package | Prerequisites, Build the Image, Verifying the Build |
| `run-container.md` | Start the product with Docker Compose | Before You Start, Run the Container, Verify, Stop |
| `run-standalone.md` | Run the product without a container | The shape of Get Started |
| `deploy-with-helm.md` | Install the Helm chart | The shape of Get Started |
| `configuration.md` | Settings and environment variables (reference) | One table for each group of settings |
| `uninstall.md` | Remove the product | A warning first, then the shape of Get Started |

Use only the pages that the product needs. Use the file name from the table when the page has that task, so that the names match across components.

## Rules

1. **One task for each page.** Do not put a build and a run in one page. If an existing page has two tasks, list the split under "Suggested pages". Split it only if the user asked for a rewrite.
2. **Same shape as Get Started.** Start with a goal sentence. Then give "Before You Start" or "Prerequisites", the numbered steps, and a "Verify" section.
3. **Each page stands alone.** Name the page that must come first, and link to it.
4. **`configuration.md` is a reference.** It lists options in tables. It has no steps. Put the 3-5 options a new user changes in the task page, and link here for the rest.
5. **Add each page** to the `toctree` of `get-started.md`. `system-requirements.md` is a child of `get-started.md`.

## Check before finishing

- Does the page have one task and a goal sentence?
- Does the page end with a Verify section, or is it a reference page?
- Is the page in the `toctree` of `get-started.md`?
- Does the file name match the task in the table?
