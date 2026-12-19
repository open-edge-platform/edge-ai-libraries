<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# System Requirements Page

Write a System Requirements page that lists the minimum and tested conditions to install and run the product. It lists requirements only. Put explanations and extra guidance in other pages.

Follow `writing-style.md` for the text. The docs-folder rules in `SKILL.md` apply.

## Page rules

1. **Requirements only.** Use short, factual text. Do not explain or give context here.
2. **Place.** The page is a child of Get Started. If the requirements are one short criterion, put them in a section of the Get Started page instead.
3. **Do not invent numbers.** Take hardware and software values from the repository (Dockerfile, Compose file, install script, `requirements.txt`, CI files) or from the user. If a value is unknown, write "Not specified". If a whole table has no reliable data, leave the table out.
4. **Tables.** Name each table with the second column header ("Validated on", "Minimum", or "Recommended"). Do not add a bold label above a table. Use up to three hardware tables, in this order:
   - **Validated on:** the hardware the team tested. This is the most useful table. Include it if you can.
   - **Minimum:** the lowest setup that makes the product work, not only start. Required if there is no "Validated on" table.
   - **Recommended:** the setup that gives the best results. It needs a measure against the minimum (for example "2x frames per second"). Required only if the other two tables are missing.
5. **Heavy workloads.** If the product uses large models, a GPU or NPU, or much memory, state the disk space and the driver versions. Do not make the requirements narrower than needed. A too narrow list stops users from trying the product.
6. **Software.** List the operating systems, and the software the product needs to run, with versions. Do not list software that only the install needs (for example an archive tool). List it in the install page, under prerequisites. Link to the install guide or script when one exists.
7. **Known issues.** Put driver or version problems here as short notes.

## Page shape

````markdown
<SPDX comment. Add the meta block only if the neighbouring pages have one.>

# System Requirements

## Hardware Requirements

| Device             | Validated on |
|--------------------|--------------|
| Processor          |              |
| Memory (RAM)       |              |
| Storage            |              |
| GPU or Accelerator |              |
| Peripherals        |              |

| Device             | Minimum |
|--------------------|---------|
| Processor          |         |
| Memory (RAM)       |         |
| Storage            |         |
| GPU or Accelerator |         |
| Peripherals        |         |

## Software Requirements

### Operating Systems

- <OS and version>

### Software

- <Package and version>

## Compatibility Notes

- <Driver or version note.>
````

## Check before finishing

- Does each value come from the repository or the user?
- Is any value that you could not check written as "Not specified"?
- Is there any explanation or extra guidance? Move it to another page.
- Is the page in a `toctree`, and does the Get Started page link to it?
