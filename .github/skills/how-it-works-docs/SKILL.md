---
name: how-it-works-docs
description: "Use when writing or rewriting a How It Works page (how-it-works.md) for a component, microservice, sample app, or installer. Explains the architecture, the main parts, and the data flow, with diagrams, in Simplified Technical English. Not for README.md, Get Started pages, API references, or user guides."
license: Apache-2.0
---

<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# How It Works Docs

Write a How It Works page that explains what the product is made of and how data moves through it. The reader already knows what the product does. The page answers: "What are the parts, and what happens when I use it?"

This skill covers `how-it-works.md` only. For `README.md`, use the `plain-docs` skill. For install steps, use the `get-started-docs` skill. Put option lists, API endpoints, and configuration tables in reference pages.

## Page rules

1. **Start with the big picture.** The first section has a short overview (3 sentences or fewer) and one architecture diagram. Say what the product takes in, what it gives out, and what sits between.
2. **Name the parts.** Add one short section for each part in the diagram. Use the same name in the diagram, the headings, and the text. For each part, say what it does, what it receives, and what it sends. A part is a process, service, or store that the user can see or set up. Describe a helper script under the part it serves.
3. **Show the flow.** Describe at least one main flow from start to end. Use a numbered list. Add a sequence diagram or flow diagram when the flow crosses 3 or more parts. A library has no data flow between services: describe the call order of the main API instead.
4. **Explain why, not how to operate.** Say why the design is this way when the reader needs it, for example why a queue sits between two parts. Put this in a short "Design Notes" section after the flow. Do not give install or run steps. Link to the Get Started page for those.
5. **Reference goes elsewhere.** Do not list every endpoint, option, or variable. Name the 3-5 that shape the design and link to the reference page.
6. **State limits.** Say what the design does not do: ports, trust boundaries, authentication, and data that is not stored. Do not leave the reader to guess.
7. **Stay true to the code.** Every box, arrow, and name must exist in the code or the configuration. If you cannot check a part, leave it out and say so in your reply.
8. **Split a long page.** Keep the page to about 200 lines, with the diagram source included. If it grows past that, move each large flow to its own page, for example `how-it-works-ingestion-flow.md`, and link to it from `how-it-works.md`. Add each new page to the `toctree`.
9. **Update, do not replace.** When you rewrite an existing page, keep a diagram that is still correct. Change only the parts that are wrong or missing. Do not replace a draw.io SVG with Mermaid.

## Diagrams

Use a diagram when a picture is faster to read than the text. Do not draw a diagram of one box.

**Choose the format:**

- **Mermaid** (a `mermaid` code block): use for flows, sequences, and simple layouts that other people will edit. GitHub and the docs site render it. Reviewers see changes in the diff.
- **draw.io SVG**: use for the main architecture diagram when it needs icons, groups, or a precise layout. Store the `.drawio.svg` file in the `_assets` folder next to the page.
- **Do not use** ASCII art, screenshots of diagrams, or PNG files that you cannot edit. If a PNG is the only choice, store the source file with it.

**Rules for every diagram:**

- Keep it to about 12 boxes or fewer. Count every box, including the clients outside the system. Do not count the border of a group. If you need more, split it into one overview and one diagram for each part.
- Label every arrow with what moves along it (a request, a frame, an event). Add the protocol or port when it matters. The 1-3 word limit does not count the protocol or port.
- Use the part names exactly as in the text.
- Show trust boundaries and the host or container borders if the reader must know where a part runs.
- Put one sentence before the diagram that says what it shows. Do not put a step or a fact only in the diagram. Say it in the text also.
- Keep the text in a box short: a noun group of 3 words or fewer. Keep an arrow label to 1-3 words. Do not write full sentences in a diagram.
- Add alt text to an image: `![Short description of what the diagram shows](./_assets/name.drawio.svg)`.

**draw.io rules:**

- Use the draw.io desktop app. It is free and open source. Download it from the draw.io releases page on GitHub (`jgraph/drawio-desktop`). Do not use the online version, because it does not keep the OEP libraries and the export settings below.
- If the user cannot install the app, use Mermaid (see below). Do not use the online version as a substitute.
- Use the two Open Edge Platform shape libraries from the Docs Team: `OEP_diagram_library.xml` (text blocks, icons, arrows) and `OEP_diagram_library_img.xml` (fixed images, such as Intel badges). In draw.io, go to File > Open library.
- Export: select the whole diagram. Go to File > Export as > SVG. Set Size to Diagram, Appearance to Automatic, and Include a copy of my diagram to Current page. Embed images and fonts. The SVG then works in light and dark mode and stays editable.
- If you cannot run the app, write the diagram as Mermaid. Tell the user which diagrams to redraw in draw.io. Do not invent an image file.

**Visual style (Intel palette, from the Docs Team diagram guidelines). It applies to draw.io diagrams:**

- **Shapes:** start from the shapes in the OEP libraries. They already have light and dark mode colors. If you color a shape by hand, set a light color and a dark color. If you do not, the diagram is hard to read in dark mode.
- **Colors, primary:** Digital Classic Blue `#0046C8`, Aqua `#00C7FD`, Carbon Tint 2 `#E9E9E9`, Carbon Shade 2 `#525252`, Cobalt Shade 3 `#040E35`.
- **Colors, secondary:** Cobalt `#1E2EB8`, Energy Blue Tint 2 `#A0EBFF`, Electric Daisy `#FFE500`, Energy Blue Tint 1 `#6DDCFF`, Electric Rust `#FE8022`, Electric Moss `#9FD541`.
- **Boxes:** use Digital Classic Blue for the main parts. Use Aqua and Carbon Tint 2 for secondary parts. Use another palette color, with a legend, for a third-party part. Add a legend if a diagram uses more than one kind of box.
- **Contrast:** use white text on a dark box (Digital Classic Blue, Cobalt, Cobalt Shade 3). Use dark text on a light box (Aqua, the tints, Carbon Tint 2, Electric Daisy).
- **Box size:** the common heights are 120 px (1-3 lines of text), 95 px (1-2 lines), and 65 px (1 line). A box can have any width. Start with 300 px and change it.
- **Group:** draw a group as a box with a light border and a bold title at the top. Put the parts of the group inside it.
- **Text:** Title is IntelOne Display 28, Medium, `#262626`. Subtitle is IntelOne Display 28, Regular, `#262626`. Body is IntelOne Text 22, Regular, `#262626` (`#FFFFFF` on a dark box). Body description is IntelOne Text 22, Italic, `#262626`. Illustration label is IntelOne Display 22, Medium, `#004A86`. Illustration overlay is IntelOne Text 20, Regular, `#004A86`. Illustration description is IntelOne Text 18, Italic, `#004A86`.
- **Connectors:** use right angles when possible. A connector can have any length. Start with about 40, 100, or 150 px. Add a label only if it helps the reader. Use a dotted line for a loose connection, or to show a different concept.

**Mermaid rules:**

- Use `flowchart` for architecture and flow. Use `sequenceDiagram` for calls between parts in time order.
- Put a part name that has special characters in quotes. Use `<br/>` for line breaks.
- Use the same colors for the same kind of part in every diagram on the page. Take the fill colors from the palette above, and use white or dark text for the contrast rule. You do not need the IntelOne fonts in Mermaid.
- Set both `fill` and `color` (text) in each `classDef`. A default text color can be unreadable on a dark theme.
- Check that the diagram renders before you finish. GitHub renders Mermaid. Check that the published docs site renders it also.

## Docs site rules

- **Links:** link only to pages inside the docs folder. Do not link to `README.md` or to source files. Use a full URL if you must point to the repository.
- **Navigation:** add the page to the `toctree` of its parent page.
- **Header:** keep the header the neighbouring pages use (license comment, and the `meta` description and keywords block if they have one).
- **Anchors:** when you rewrite an existing page, search the repository for links to its headings. Keep those headings, or list the links that now break in your reply.
- **Assets:** put images in `_assets` next to the page. Use relative paths.

## Writing style

Based on a subset of [ASD-STE100](https://www.asd-ste100.org/) (Simplified Technical English). This is not strict STE: its dictionary has no software terms, so use the terms the project already uses.

- **Instruction steps:** 20 words or fewer. **Descriptive sentences:** 25 words or fewer. **Paragraphs:** 6 sentences or fewer, one topic each.
- **One idea in each sentence.** Write "The parser reads the frame. The parser sends the labels to the broker." as two sentences.
- **Active voice.** Write "The router sends the request to the model server", not "The request is sent".
- **Name the actor.** Say which part does each action. Do not write "the data is processed".
- **Simple verbs.** Use "use", not "leverage"; "start", not "orchestrate"; "send", not "dispatch".
- **One word for one meaning.** Use one name for each part across the diagram and the text.
- **Short noun groups.** Use 3 nouns or fewer in a row.
- **Keep articles.** Write "The service reads the file", not "Service reads file".
- **Simple verb forms.** Use the simple present for how the product works: "The parser reads the frame." Use the simple past only for what happened. Use the simple future for what happens next. Do not write "has read" or "is reading". Use an "-ing" word only as a name, for example "the logging service". A heading can use an "-ing" noun ("Streaming").
- **Common words.** Write "use", not "utilize"; "near", not "in close proximity"; "allow", not "enable" when you can. Do not use words such as "advertise", "reachable", "wired", or "rejects" when a simple word works ("show", "can connect", "set up", "refuses").
- **Warnings:** start a warning with a command or a condition: "Do not expose port 8010. The service has no authentication."
- **No idioms and no marketing words.** Do not write "seamless", "powerful", or "under the hood".
- **Only state facts you checked.** Do not write numbers for speed, size, or capacity unless you measured them. If you did not measure, write "large" or "small".

## Page shape

````markdown
<license comment and meta header, as in the neighbouring pages>

# How It Works

<What the product takes in, what it gives out, in 3 sentences or fewer.>

## Architecture

<One sentence that says what the diagram shows.>

```mermaid
flowchart TD
    A["<Part>"] -- "<what moves>" --> B["<Part>"]
```

<If the page has a draw.io diagram, use `![<What the diagram shows>](./_assets/<name>.drawio.svg)` here instead. Do not link to a file that does not exist.>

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

## Limits and Trust Boundaries

- <What the design does not do, and what the user must secure.>

## Learn More

<Add this section only for pages that exist. Do not guess a path.>

- [<Reference page>](<path>)
- [Get Started](<path>)
````

## Before Finishing

- Does every box and arrow in each diagram exist in the code or the configuration?
- Does each diagram use the same part names as the text, and does each arrow have a label?
- Does each diagram have alt text or a lead-in sentence, and does the text say everything the diagram says?
- Is any diagram bigger than about 12 boxes? Split it.
- Does the Mermaid render, or is the `.drawio.svg` exported with embedded fonts and a copy of the diagram?
- Is any step longer than 20 words, any description longer than 25 words, or any sentence in passive voice? Rewrite it.
- Does any sentence have two ideas, or use "has read", "is reading", or a word such as "utilize"? Split it or use a simple word.
- Does any box have a full sentence, or any arrow label have more than 3 words? Shorten it.
- Is install, run, or option-list content in the page? Move it and link to it.
- Does the page state limits and trust boundaries?
- Do all links and image paths resolve, and do they all stay inside the docs folder?
- Is the page in a `toctree`?
- Did you state anything you cannot check (speeds, sizes, versions)? Measure it or remove it.
