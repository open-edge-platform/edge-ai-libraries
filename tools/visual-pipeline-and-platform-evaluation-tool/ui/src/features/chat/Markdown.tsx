// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import type { ReactNode } from "react";

// Renders the Markdown subset LLMs commonly produce as React elements; raw HTML is never interpreted.

const INLINE_PATTERN =
  /(`[^`\n]+`)|(\*\*[^*\n]+?\*\*|__[^_\n]+?__)|(\*[^*\s](?:[^*\n]*[^*\s])?\*|_[^_\s](?:[^_\n]*[^_\s])?_)|(\[[^\]\n]+\]\(https?:\/\/[^)\s]+\))/g;

function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  let last = 0;
  for (const match of text.matchAll(INLINE_PATTERN)) {
    const [token, code, bold, italic, link] = match;
    const key = `${keyPrefix}-${match.index}`;
    if (match.index > last) nodes.push(text.slice(last, match.index));
    if (code) {
      nodes.push(
        <code
          key={key}
          className="rounded bg-background px-1 py-0.5 font-mono text-[0.85em]"
        >
          {code.slice(1, -1)}
        </code>,
      );
    } else if (bold) {
      nodes.push(
        <strong key={key} className="font-semibold">
          {renderInline(bold.slice(2, -2), key)}
        </strong>,
      );
    } else if (italic) {
      nodes.push(<em key={key}>{renderInline(italic.slice(1, -1), key)}</em>);
    } else if (link) {
      const separator = link.indexOf("](");
      nodes.push(
        <a
          key={key}
          href={link.slice(separator + 2, -1)}
          target="_blank"
          rel="noopener noreferrer"
          className="text-primary underline underline-offset-4"
        >
          {link.slice(1, separator)}
        </a>,
      );
    } else {
      nodes.push(token);
    }
    last = match.index + token.length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

const HEADING = /^(#{1,6})\s+(.*)$/;
const UNORDERED_ITEM = /^\s*[-*+]\s+(.*)$/;
const ORDERED_ITEM = /^\s*\d+[.)]\s+(.*)$/;
const RULE = /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/;
const FENCE = /^\s*```/;

const HEADING_CLASS = [
  "text-lg font-semibold",
  "text-base font-semibold",
  "font-semibold",
  "font-semibold",
  "font-medium",
  "font-medium",
];

export function Markdown({ text }: { text: string }) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let index = 0;
  while (index < lines.length) {
    const line = lines[index];
    const key = `b${index}`;
    if (FENCE.test(line)) {
      const code: string[] = [];
      index += 1;
      // An unclosed fence (still streaming) runs to the end of the text.
      while (index < lines.length && !FENCE.test(lines[index])) {
        code.push(lines[index]);
        index += 1;
      }
      index += 1;
      blocks.push(
        <pre
          key={key}
          className="overflow-x-auto rounded bg-background p-3 font-mono text-xs"
        >
          <code>{code.join("\n")}</code>
        </pre>,
      );
      continue;
    }
    if (!line.trim()) {
      index += 1;
      continue;
    }
    const heading = HEADING.exec(line);
    if (heading) {
      blocks.push(
        <p key={key} className={HEADING_CLASS[heading[1].length - 1]}>
          {renderInline(heading[2], key)}
        </p>,
      );
      index += 1;
      continue;
    }
    if (RULE.test(line)) {
      blocks.push(<hr key={key} className="border-border" />);
      index += 1;
      continue;
    }
    const ordered = ORDERED_ITEM.test(line);
    if (ordered || UNORDERED_ITEM.test(line)) {
      const pattern = ordered ? ORDERED_ITEM : UNORDERED_ITEM;
      const items: ReactNode[] = [];
      while (index < lines.length && pattern.test(lines[index])) {
        const item = pattern.exec(lines[index])?.[1] ?? "";
        items.push(
          <li key={index}>{renderInline(item, `${key}-${index}`)}</li>,
        );
        index += 1;
      }
      blocks.push(
        ordered ? (
          <ol key={key} className="list-decimal space-y-1 pl-5">
            {items}
          </ol>
        ) : (
          <ul key={key} className="list-disc space-y-1 pl-5">
            {items}
          </ul>
        ),
      );
      continue;
    }
    const paragraph: string[] = [];
    while (
      index < lines.length &&
      lines[index].trim() &&
      !FENCE.test(lines[index]) &&
      !HEADING.test(lines[index]) &&
      !RULE.test(lines[index]) &&
      !UNORDERED_ITEM.test(lines[index]) &&
      !ORDERED_ITEM.test(lines[index])
    ) {
      paragraph.push(lines[index]);
      index += 1;
    }
    blocks.push(
      <p key={key} className="whitespace-pre-wrap break-words">
        {renderInline(paragraph.join("\n"), key)}
      </p>,
    );
  }
  return <div className="space-y-2">{blocks}</div>;
}
