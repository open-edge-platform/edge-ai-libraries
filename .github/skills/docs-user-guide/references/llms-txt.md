<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# llms.txt

Write an `llms.txt` file that gives an AI agent a short summary of a project and links to the docs that hold the detail.

The format follows [llmstxt.org](https://llmstxt.org/) (v2.1). The file is an index. It does not copy content from the docs.

A "project" below means whatever the repository documents as one unit: a component, a sample application, or the whole repository when it holds one project.

## Check that the docs are published

An `llms.txt` file helps an AI tool read the docs without crawling web pages. It is useful when the project docs are published. Check this before you write or suggest the file:

1. Look in `.github/workflows/` for a workflow that builds or publishes docs. Find an entry whose path filter or `docs_directory` covers the docs folder of the project. In this repository, `documentation-check.yaml` lists the published projects, with one `<project>/docs/**` filter for each.
2. If you find an entry, write the file.
3. If you find none, do not write or suggest the file. Say in your reply that the project docs are not published and the file was skipped.
4. If the user asks for the file for an unpublished project, write it with relative links and say in your reply that the docs are not published.

## Where the file goes

- Put one file in each project, in the folder that holds the docs `index.md`. Examples: `<project>/docs/user-guide/llms.txt`, `<project>/docs/llms.txt`, or `docs/llms.txt` in a single-project repository.
- If the project has no docs folder, put the file in the project root, next to its `README.md`.
- The file covers the pages under its folder. In a repository with many projects, write one file for each project. Do not write one file that covers all of them.
- Set `Base URL:` only if the published site serves the linked `.md` pages at that URL. If the site serves only `.html` pages, or the URL changes with each release, use relative links. They then resolve against wherever the file is fetched from, such as the repository.

## Format

Use these parts, in this order:

1. **H1:** the project name. This is the only required part.
2. **Blockquote:** 1-3 sentences. Say what it is, who uses it, and what problem it solves.
3. **`Base URL:` line:** optional. Add it only under the condition in "Where the file goes".
4. **Notes:** optional. Short paragraphs or bullets for facts an agent must know before it reads a page (limits, unsupported cases, naming rules). Use H3 or lower. H1 and H2 are reserved.
5. **H2 sections:** each has an optional one-line summary and a list of links. Write each link as `- [Page title](path/page.md): what the page covers`.

Template:

````markdown
# Project name

> What it is, who uses it, and what problem it solves.

Base URL: https://docs.example.com/project/

Important notes:

- A limit or rule the agent must know.

## Get started

- [Get Started](get-started.md): Install and run the project.

## Concepts

- [How It Works](how-it-works.md): Parts of the project and the data flow.

## Reference

- [API Reference](api-reference.md): REST endpoints, requests, and responses.

## Optional

- [Release Notes](release-notes.md): Changes in each version.
````

## Rules

1. **Get the facts from the repo first.** Read the README and the docs pages. Find the docs folder first, because the name differs between repositories (`docs/`, `docs/user-guide/`, or another name). Use these pages for the summary and the descriptions.
2. **Ask the user for what the repo does not say.** This includes real users or products, the published docs URL, and known limits. Do not invent them.
3. **Link only to pages that exist.** Check every path. Prefer `.md` pages in the docs folder. Link to an external page only when it is the best source, and use a full URL.
4. **Describe every link.** After the colon, write what the page covers and when to read it. Keep it to 15 words or fewer. Do not repeat the page title.
5. **Group by task, not by folder.** Typical sections: Get started, Concepts, Guides, Reference, Optional.
6. **Put secondary pages in `## Optional`.** Agents can skip this section when context is short. Use it for release notes, changelogs, and troubleshooting history.
7. **Keep it small.** Aim for 60 lines or fewer, and about 20 links or fewer. Link to an index page instead of listing every page of a large section.
8. **Do not copy docs content.** Do not paste commands, config tables, or endpoint lists. Link to the page.
   If the repo has an agent-instruction file (for example `AGENTS.md`), link to it. Do not copy its commands or rules into `llms.txt`.
9. **Use the writing style in `writing-style.md`.** Sentences of 25 words or fewer, active voice, simple verbs, one word for one meaning.
10. **Cover the licence outside the file.** An `llms.txt` file has no comment syntax. Use the licence mechanism the repository already uses for files without comments, such as a `.license` file or a `REUSE.toml` entry. Look at how it covers a similar file, for example `.gitignore`.

## Keep it current

Update `llms.txt` when you add, rename, or remove a docs page it links to.

## Before finishing

- Is there exactly one H1, and does it match the project name?
- Does the blockquote say what it is, who uses it, and what problem it solves, with no marketing words?
- Does every link point to a file that exists?
- Does every link have a description of 15 words or fewer?
- Is any content copied from the docs? Replace it with a link.
- Did you invent a user, product, URL, or limit? Remove it or ask the user.
- Test the file: give an agent only the `llms.txt` and ask it 3 questions about the project. Check that it finds the right pages.
