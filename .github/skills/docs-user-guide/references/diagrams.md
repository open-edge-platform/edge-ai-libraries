<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Diagrams

Rules for a diagram on any docs page. The Open Edge Platform Docs Team uses draw.io for every diagram. Use a diagram when a picture is faster to read than the text. Do not draw a diagram of one box.

## Format

- **draw.io SVG:** use for every architecture, flow, and sequence diagram. Store the `.drawio.svg` file in the `_assets` folder next to the page.
- **Do not use** Mermaid, ASCII art, screenshots of diagrams, or PNG files that you cannot edit. If a PNG is the only choice, store the source file with it.
- **Do not use** the draw.io online version or the VS Code draw.io plugin. The online version is not allowed for security reasons. The Docs Team does not recommend the plugin because its regulatory status is unclear.

## Rules for every diagram

- Keep it to about 12 boxes or fewer. Count every box, including the clients outside the system. Do not count the border of a group. If you need more, split it into one overview and one diagram for each part.
- Label every arrow with what moves along it (a request, a frame, an event). Add the protocol or port when it matters. The 1-3 word limit does not count the protocol or port.
- Use the part names exactly as in the text.
- Show trust boundaries and the host or container borders if the reader must know where a part runs.
- Put one sentence before the diagram that says what it shows. Do not put a step or a fact only in the diagram. Say it in the text also.
- Keep the text in a box short: a noun group of 3 words or fewer. Keep an arrow label to 1-3 words. Do not write full sentences in a diagram.
- Add alt text to an image: `![Short description of what the diagram shows](./_assets/name.drawio.svg)`.

## draw.io rules

- Use the draw.io desktop app. It is free and open source, and it has an installer version and a portable version. Download it from the draw.io releases page on GitHub (`jgraph/drawio-desktop`).
- Use the two Open Edge Platform shape libraries from the Docs Team: `OEP_diagram_library.xml` (text blocks, icons, arrows) and `OEP_image_library.xml` (fixed images, such as Intel badges). In draw.io, go to File > Open library. Ask the Docs Team if you need a shape that is not in a library.
- Export: select the whole diagram with Ctrl+A. Go to File > Export as > SVG. Set Size to Diagram, Appearance to Automatic, and Include a copy of my diagram to Current page. Embed images and fonts. The SVG then works in light and dark mode and stays editable.

## If you cannot run the app

An AI agent usually cannot run the desktop app. Do this instead:

1. Write the diagram as a draw.io source file (`<name>.drawio`) in the `_assets` folder. Use the OEP palette below.
2. Do not link to a `.drawio.svg` file that does not exist. Write the page text so that it says everything the diagram would say.
3. In your reply, ask the user to open the `.drawio` file in the desktop app, check it, and export it to `<name>.drawio.svg` with the settings above. Then add the image to the page.

Do not use Mermaid as a substitute. Do not use the online version.

If a page already has a Mermaid diagram, keep it. If it is wrong, correct it in Mermaid. Do not delete it or replace it with text before the `.drawio.svg` file exists. Report it as a gap, and list the draw.io replacement under "To add" in your reply.

## Visual style

This is the Intel palette from the Docs Team diagram guidelines.

- **Shapes:** start from the shapes in the OEP libraries. They already have light and dark mode colors. If you color a shape by hand, set a light color and a dark color. If you do not, the diagram is hard to read in dark mode.
- **Colors, primary:** Digital Classic Blue `#0046C8`, Aqua `#00C7FD`, Carbon Tint 2 `#E9E9E9`, Carbon Shade 2 `#525252`, Cobalt Shade 3 `#040E35`.
- **Colors, secondary:** Cobalt `#1E2EB8`, Energy Blue Tint 2 `#A0EBFF`, Electric Daisy `#FFE500`, Energy Blue Tint 1 `#6DDCFF`, Electric Rust `#FE8022`, Electric Moss `#9FD541`.
- **Boxes:** use Digital Classic Blue for the main parts, which are the parts of this product. Use Aqua for secondary parts of the product. Use Electric Moss for a third-party part. Use Carbon Tint 2 for a client or system outside the product. Add a legend if a diagram uses more than one kind of box.
- **Contrast:** use white text on a dark box (Digital Classic Blue, Cobalt, Cobalt Shade 3). Use dark text on a light box (Aqua, the tints, Carbon Tint 2, Electric Daisy).
- **Box size:** the common heights are 120 px (1-3 lines of text), 95 px (1-2 lines), and 65 px (1 line). A box can have any width. Start with 300 px and change it.
- **Group:** draw a group as a box with a light border and a bold title at the top. Put the parts of the group inside it.
- **Text:** Title is IntelOne Display 28, Medium, `#262626`. Subtitle is IntelOne Display 28, Regular, `#262626`. Body is IntelOne Text 22, Regular, `#262626` (`#FFFFFF` on a dark box). Body description is IntelOne Text 22, Italic, `#262626`. Illustration label is IntelOne Display 22, Medium, `#004A86`. Illustration overlay is IntelOne Text 20, Regular, `#004A86`. Illustration description is IntelOne Text 18, Italic, `#004A86`.
- **Connectors:** use right angles when possible. A connector can have any length. Start with about 40, 100, or 150 px. Add a label only if it helps the reader. Use a dotted line for a loose connection, or to show a different concept.

## Check before finishing

- Does every box and arrow exist in the code or the configuration?
- Does the diagram use the same part names as the text, and does each arrow have a label?
- Does the diagram have alt text or a lead-in sentence, and does the text say everything the diagram says?
- Is the diagram bigger than about 12 boxes? Split it.
- Is the `.drawio.svg` exported with embedded fonts and a copy of the diagram? If you could not export it, did you leave the `.drawio` source and tell the user?
- Does any box have a full sentence, or any arrow label have more than 3 words? Shorten it.
