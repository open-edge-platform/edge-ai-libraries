<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Diagrams

Rules for a diagram on any docs page. Use a diagram when a picture is faster to read than the text. Do not draw a diagram of one box.

## Choose the format

- **Mermaid** (a `mermaid` code block): use for flows, sequences, and simple layouts that other people will edit. GitHub and the docs site render it. Reviewers see changes in the diff.
- **draw.io SVG**: use for the main architecture diagram when it needs icons, groups, or a precise layout. Store the `.drawio.svg` file in the `_assets` folder next to the page.
- **Do not use** ASCII art, screenshots of diagrams, or PNG files that you cannot edit. If a PNG is the only choice, store the source file with it.

## Rules for every diagram

- Keep it to about 12 boxes or fewer. Count every box, including the clients outside the system. Do not count the border of a group. If you need more, split it into one overview and one diagram for each part.
- Label every arrow with what moves along it (a request, a frame, an event). Add the protocol or port when it matters. The 1-3 word limit does not count the protocol or port.
- Use the part names exactly as in the text.
- Show trust boundaries and the host or container borders if the reader must know where a part runs.
- Put one sentence before the diagram that says what it shows. Do not put a step or a fact only in the diagram. Say it in the text also.
- Keep the text in a box short: a noun group of 3 words or fewer. Keep an arrow label to 1-3 words. Do not write full sentences in a diagram.
- Add alt text to an image: `![Short description of what the diagram shows](./_assets/name.drawio.svg)`.

## draw.io rules

- Use the draw.io desktop app. It is free and open source. Download it from the draw.io releases page on GitHub (`jgraph/drawio-desktop`). Do not use the online version, because it does not keep the OEP libraries and the export settings below.
- If the user cannot install the app, use Mermaid. Do not use the online version as a substitute.
- Use the two Open Edge Platform shape libraries from the Docs Team: `OEP_diagram_library.xml` (text blocks, icons, arrows) and `OEP_diagram_library_img.xml` (fixed images, such as Intel badges). In draw.io, go to File > Open library.
- Export: select the whole diagram. Go to File > Export as > SVG. Set Size to Diagram, Appearance to Automatic, and Include a copy of my diagram to Current page. Embed images and fonts. The SVG then works in light and dark mode and stays editable.
- If you cannot run the app, write the diagram as Mermaid. Tell the user which diagrams to redraw in draw.io. Do not invent an image file.

## Visual style

This is the Intel palette from the Docs Team diagram guidelines. It applies to draw.io diagrams. Mermaid diagrams use the same fill colors and the same box roles.

- **Shapes:** start from the shapes in the OEP libraries. They already have light and dark mode colors. If you color a shape by hand, set a light color and a dark color. If you do not, the diagram is hard to read in dark mode.
- **Colors, primary:** Digital Classic Blue `#0046C8`, Aqua `#00C7FD`, Carbon Tint 2 `#E9E9E9`, Carbon Shade 2 `#525252`, Cobalt Shade 3 `#040E35`.
- **Colors, secondary:** Cobalt `#1E2EB8`, Energy Blue Tint 2 `#A0EBFF`, Electric Daisy `#FFE500`, Energy Blue Tint 1 `#6DDCFF`, Electric Rust `#FE8022`, Electric Moss `#9FD541`.
- **Boxes:** use Digital Classic Blue for the main parts, which are the parts of this product. Use Aqua for secondary parts of the product. Use Electric Moss for a third-party part. Use Carbon Tint 2 for a client or system outside the product. Add a legend if a diagram uses more than one kind of box. In Mermaid, write the legend as a sentence under the diagram, because a box in the diagram counts toward the box limit.
- **Contrast:** use white text on a dark box (Digital Classic Blue, Cobalt, Cobalt Shade 3). Use dark text on a light box (Aqua, the tints, Carbon Tint 2, Electric Daisy).
- **Box size:** the common heights are 120 px (1-3 lines of text), 95 px (1-2 lines), and 65 px (1 line). A box can have any width. Start with 300 px and change it.
- **Group:** draw a group as a box with a light border and a bold title at the top. Put the parts of the group inside it.
- **Text:** Title is IntelOne Display 28, Medium, `#262626`. Subtitle is IntelOne Display 28, Regular, `#262626`. Body is IntelOne Text 22, Regular, `#262626` (`#FFFFFF` on a dark box). Body description is IntelOne Text 22, Italic, `#262626`. Illustration label is IntelOne Display 22, Medium, `#004A86`. Illustration overlay is IntelOne Text 20, Regular, `#004A86`. Illustration description is IntelOne Text 18, Italic, `#004A86`.
- **Connectors:** use right angles when possible. A connector can have any length. Start with about 40, 100, or 150 px. Add a label only if it helps the reader. Use a dotted line for a loose connection, or to show a different concept.

## Mermaid rules

- Use `flowchart` for architecture and flow. Use `sequenceDiagram` for calls between parts in time order.
- Put a part name that has special characters in quotes. Use `<br/>` for line breaks.
- Use the same colors for the same kind of part in every diagram on the page. Take the fill colors and box roles from the palette above, and use white or dark text for the contrast rule. You do not need the IntelOne fonts in Mermaid. Mermaid has no light and dark pair for one color, so use mid-tone fills from the palette with a stroke, and check both themes when you can.
- Set both `fill` and `color` (text) in each `classDef`. A default text color can be unreadable on a dark theme.
- Check that the diagram renders before you finish. GitHub renders Mermaid. Check that the published docs site renders it also.

## Check before finishing

- Does every box and arrow exist in the code or the configuration?
- Does the diagram use the same part names as the text, and does each arrow have a label?
- Does the diagram have alt text or a lead-in sentence, and does the text say everything the diagram says?
- Is the diagram bigger than about 12 boxes? Split it.
- Does the Mermaid render, or is the `.drawio.svg` exported with embedded fonts and a copy of the diagram?
- Does any box have a full sentence, or any arrow label have more than 3 words? Shorten it.
