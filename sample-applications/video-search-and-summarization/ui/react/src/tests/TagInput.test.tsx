// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import TagInput from '../components/Videos/TagInput';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

const setup = (value: string[] = []) => {
  const onChange = vi.fn();
  render(<TagInput value={value} onChange={onChange} suggestions={['Lobby', 'dock']} />);
  const input = screen.getByRole('combobox');
  fireEvent.focus(input);
  return { input, onChange };
};

describe('TagInput', () => {
  it('does not add a suggestion when Enter is pressed on an empty input', () => {
    const { input, onChange } = setup();

    fireEvent.keyDown(input, { key: 'Enter' });

    expect(onChange).not.toHaveBeenCalled();
  });

  it('adds the highlighted suggestion after arrowing into the list', () => {
    const { input, onChange } = setup();

    fireEvent.keyDown(input, { key: 'ArrowDown' });
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    fireEvent.keyDown(input, { key: 'Enter' });

    expect(onChange).toHaveBeenCalledWith(['dock']);
  });

  it('reuses the known casing and skips case-insensitive duplicates', () => {
    const first = setup();
    fireEvent.change(first.input, { target: { value: 'LOBBY' } });
    fireEvent.keyDown(first.input, { key: 'Enter' });
    expect(first.onChange).toHaveBeenCalledWith(['Lobby']);
  });

  it('ignores a tag that differs only by case from one already added', () => {
    const { input, onChange } = setup(['e2e']);

    fireEvent.change(input, { target: { value: 'E2E' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    expect(onChange).not.toHaveBeenCalled();
  });
});
