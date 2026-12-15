<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# How It Works Page

Write a How It Works page that explains what the product is made of and how data moves through it. The reader already knows what the product does. The page answers: "What are the parts, and what happens when I use it?"

This reference covers `how-it-works.md` only. For install steps, see `get-started.md`. Put option lists, API endpoints, and configuration tables in reference pages.

Follow `writing-style.md` for the text and `diagrams.md` for every diagram.

## Page rules

1. **Start with the big picture.** The first section has a short overview (3 sentences or fewer) and one architecture diagram. Say what the product takes in, what it gives out, and what sits between.
2. **Name the parts.** Add one short section for each part in the diagram. Use the same name in the diagram, the headings, and the text. If the deployment name (for example a Compose service) differs from the name in the docs, use the deployment name in headings and the diagram, and give the docs name once in parentheses. For each part, say what it does, what it receives, and what it sends. A part is a process, service, or store that the user can see or set up. Describe a helper script under the part it serves.
3. **Show the flow.** Describe at least one main flow from start to end. Use a numbered list. If the product has more than one main flow (for example a camera-driven and an agent-driven flow), use one sub-heading for each flow. Add a sequence diagram or flow diagram when the flow crosses 3 or more parts. A library has no data flow between services: describe the call order of the main API instead.
4. **Explain why, not how to operate.** Say why the design is this way when the reader needs it, for example why a queue sits between two parts. Put this in a short "Design Notes" section after the flow. Do not give install or run steps. Link to the Get Started page for those.
5. **Reference goes elsewhere.** Do not list every endpoint, option, or variable. Name the 3-5 that shape the design and link to the reference page.
6. **State limits.** Say what the design does not do: ports, trust boundaries, authentication, and data that is not stored. Do not leave the reader to guess.
7. **Stay true to the code.** Every box, arrow, and name must exist in the code or the configuration. If you cannot check a part, leave it out and say so in your reply.
8. **Split a long page.** Keep the page to about 200 lines, with the diagram source included. If it grows past that, move each large flow to its own page, for example `how-it-works-ingestion-flow.md`, and link to it from `how-it-works.md`. Add each new page to the `toctree`.
9. **Update, do not replace.** First look for an existing architecture diagram: the `_assets` folder next to the page, the docs folder, and the current page. Use it if it is still correct, and change only the parts that are wrong or missing. Do not replace a draw.io SVG with Mermaid. If you cannot tell whether it is correct, ask the user.
10. **Assets.** Put images in `_assets` next to the page. Use relative paths.
11. **Variants.** If the product has more than one runtime or deployment mode (for example host and sandbox), draw the default one. Describe each variant in a short section under Components, and say which parts move and which stay.

## Page shape

````markdown
<header as in the neighbouring pages. Omit it if they have none.>

# How It Works

<What the product takes in, what it gives out, in 3 sentences or fewer.>

## Architecture

<One sentence that says what the diagram shows.>

```mermaid
flowchart TD
    A["<Part>"] -- "<what moves>" --> B["<Part>"]
```

<If the page has a draw.io diagram, use `![<What the diagram shows>](./_assets/<name>.drawio.svg)` here instead. Do not link to a file that does not exist.>

<Legend: one sentence that says what each box color means. Add it if the diagram uses more than one kind of box.>

## Components

### <Part name>

<What it does, what it receives, what it sends.>

### <Part name>

<...>

## Data Flow

1. <The client does X.>
2. <The service does Y.>
3. <The service returns Z.>

```mermaid
sequenceDiagram
    participant A as <Part>
    participant B as <Part>
    A->>B: <what moves>
```

## Design Notes

- <Why the design is this way, in one line.>

## Limits and Trust Boundaries

- <What the design does not do, and what the user must secure.>

## Learn More

<Add this section only for pages that exist. Do not guess a path.>

- [<Reference page>](<path>)
- [Get Started](<path>)
````

## Check before finishing

- Does the page state limits and trust boundaries?
- Is install, run, or option-list content in the page? Move it and link to it.
- Does each diagram pass the checks in `diagrams.md`?
- Does the text say everything the diagrams say?
- Did you state anything you cannot check (speeds, sizes, versions)? Measure it or remove it.
