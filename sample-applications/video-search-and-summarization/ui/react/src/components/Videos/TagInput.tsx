// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { DismissibleTag } from '@carbon/react';
import { FC, KeyboardEvent, useId, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';

export interface TagInputProps {
  id?: string;
  value: string[];
  onChange: (tags: string[]) => void;
  suggestions?: string[];
  disabled?: boolean;
  labelledBy?: string;
}

export const normalizeTag = (tag: string) => tag.trim().replace(/,/g, '');

const hasTag = (tags: string[], tag: string) => tags.some((curr) => curr.toLowerCase() === tag.toLowerCase());

/** Free-text tag entry with suggestions from the tags the server knows. */
const TagInput: FC<TagInputProps> = ({ id, value, onChange, suggestions = [], disabled, labelledBy }) => {
  const { t } = useTranslation();
  const listId = useId();
  const [draft, setDraft] = useState('');
  const [focused, setFocused] = useState(false);
  // -1 until the user arrows into the suggestions, so Enter never picks one by surprise.
  const [active, setActive] = useState(-1);

  const matches = useMemo(() => {
    const query = draft.trim().toLowerCase();
    return suggestions
      .filter((tag) => !hasTag(value, tag) && (!query || tag.toLowerCase().includes(query)))
      .slice(0, 8);
  }, [draft, suggestions, value]);

  const add = (raw: string) => {
    const typed = normalizeTag(raw);
    // Reuse the casing of a tag the server already knows so "Lobby" and "lobby" don't both get created.
    const tag = suggestions.find((known) => known.toLowerCase() === typed.toLowerCase()) ?? typed;
    if (tag && !hasTag(value, tag)) onChange([...value, tag]);
    setDraft('');
    setActive(-1);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    const menuOpen = focused && matches.length > 0;
    if (event.key === 'ArrowDown' && menuOpen) {
      event.preventDefault();
      setActive((index) => (index + 1) % matches.length);
    } else if (event.key === 'ArrowUp' && menuOpen) {
      event.preventDefault();
      setActive((index) => (index <= 0 ? matches.length - 1 : index - 1));
    } else if (event.key === 'Enter' || event.key === ',') {
      event.preventDefault();
      if (menuOpen && event.key === 'Enter' && matches[active]) add(matches[active]);
      else if (draft.trim()) add(draft);
    } else if (event.key === 'Backspace' && !draft && value.length > 0) {
      onChange(value.slice(0, -1));
    } else if (event.key === 'Escape' && menuOpen) {
      // Close the suggestions, not the surrounding dialog.
      event.preventDefault();
      event.stopPropagation();
      setFocused(false);
    }
  };

  const showMenu = focused && !disabled && matches.length > 0;

  return (
    <div className='vlib-taginput'>
      <div className='vlib-taginput__box'>
        {value.map((tag) => (
          <DismissibleTag
            key={tag}
            type='blue'
            size='sm'
            text={tag}
            title={t('libRemoveTag', { tag })}
            disabled={disabled}
            onClose={() => onChange(value.filter((curr) => curr !== tag))}
          />
        ))}
        <input
          id={id}
          type='text'
          role='combobox'
          aria-expanded={showMenu}
          aria-controls={listId}
          aria-autocomplete='list'
          aria-labelledby={labelledBy}
          placeholder={t('libAddTag')}
          value={draft}
          disabled={disabled}
          onChange={(event) => {
            const next = event.target.value;
            if (next.includes(',')) {
              next.split(',').slice(0, -1).forEach(add);
              setDraft(next.split(',').pop() ?? '');
            } else {
              setDraft(next);
              setActive(-1);
            }
          }}
          onKeyDown={onKeyDown}
          onFocus={() => setFocused(true)}
          onBlur={() => {
            setFocused(false);
            if (draft.trim()) add(draft);
          }}
        />
      </div>
      {showMenu && (
        <ul id={listId} role='listbox' aria-label={t('libTagSuggestions')} className='vlib-taginput__menu'>
          {matches.map((tag, index) => (
            <li
              key={tag}
              role='option'
              aria-selected={index === active}
              // mousedown keeps focus in the input so blur does not add the draft.
              onMouseDown={(event) => {
                event.preventDefault();
                add(tag);
              }}
            >
              {tag}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
};

export default TagInput;
