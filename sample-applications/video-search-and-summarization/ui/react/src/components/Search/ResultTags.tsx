// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { createContext, FC, useContext } from 'react';
import styled from 'styled-components';
import { tagPaletteEntry } from '../../utils/tagPalette';

/** Tag entries can arrive as plain strings or as objects from the search index. */
interface TagObject {
  tag?: unknown;
  name?: unknown;
  label?: unknown;
}

/** Normalize `metadata.tags`, which may be an array, a CSV string, or objects. */
export const normalizeTags = (rawTags: unknown): string[] => {
  let entries: unknown[] = [];
  if (Array.isArray(rawTags)) {
    entries = rawTags;
  } else if (typeof rawTags === 'string' && rawTags.trim()) {
    entries = rawTags.split(',');
  }

  return entries
    .map((entry) => {
      if (typeof entry === 'string') return entry.trim();
      if (entry && typeof entry === 'object') {
        const { tag, name, label } = entry as TagObject;
        const tagValue = tag ?? name ?? label ?? '';
        return typeof tagValue === 'string' ? tagValue.trim() : '';
      }
      return String(entry ?? '').trim();
    })
    .filter((tag) => tag.length > 0);
};

/** Tag -> palette slot for the result set on screen; see `buildTagPaletteIndex`. */
export const TagPaletteContext = createContext<ReadonlyMap<string, number> | undefined>(undefined);

/** Chip fill for a tag, matching the colour of its group in "group by tag". */
export const tagColor = (tag: string, index?: ReadonlyMap<string, number>): string =>
  tagPaletteEntry(tag, index).strong;

const TagList = styled.div`
  display: flex;
  flex-wrap: wrap;
  gap: 0.25rem;
`;

const TagChip = styled.span`
  color: white;
  padding: 0.125rem 0.5rem;
  border-radius: 999px;
  font-size: 0.75rem;
  font-weight: 400;
`;

export interface ResultTagsProps {
  tags: string[];
  className?: string;
}

/** A search hit's tags as chips; renders nothing when there are none. */
export const ResultTags: FC<ResultTagsProps> = ({ tags, className }) => {
  const paletteIndex = useContext(TagPaletteContext);
  if (tags.length === 0) return null;
  return (
    <TagList className={className} data-testid='result-tags'>
      {tags.map((tag, idx) => (
        <TagChip key={`${idx}-${tag}`} style={{ backgroundColor: tagColor(tag, paletteIndex) }}>
          {tag}
        </TagChip>
      ))}
    </TagList>
  );
};
