// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { act, fireEvent, render, screen } from '@testing-library/react';
import { FC, useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { PEEK_CLOSE_DELAY_MS, PEEK_OPEN_DELAY_MS, usePanelPeek } from '../hooks/usePanelPeek';

const Panel: FC = () => {
  const [collapsed, setCollapsed] = useState(true);
  const { ref, peek, handlers } = usePanelPeek<HTMLDivElement>(collapsed);
  return (
    <div ref={ref} data-testid='panel' data-peek={peek} {...handlers}>
      <button type='button' data-testid='item'>
        Item
      </button>
      <button type='button' data-peek-ignore='' data-testid='handle' onClick={() => setCollapsed((c) => !c)}>
        Toggle
      </button>
      <span data-testid='collapsed'>{String(collapsed)}</span>
    </div>
  );
};

const peekState = () => screen.getByTestId('panel').getAttribute('data-peek');
const advance = (ms: number) => act(() => vi.advanceTimersByTime(ms));

describe('usePanelPeek', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('peeks after hover intent and closes after the pointer leaves', () => {
    render(<Panel />);
    fireEvent.pointerOver(screen.getByTestId('item'), { pointerType: 'mouse' });
    advance(PEEK_OPEN_DELAY_MS - 1);
    expect(peekState()).toBe('false');
    advance(1);
    expect(peekState()).toBe('true');

    // Clicking an item does not pin the panel.
    fireEvent.click(screen.getByTestId('item'));
    fireEvent.pointerLeave(screen.getByTestId('panel'), { pointerType: 'mouse' });
    advance(PEEK_CLOSE_DELAY_MS);
    expect(peekState()).toBe('false');
    expect(screen.getByTestId('collapsed').textContent).toBe('true');
  });

  it('ignores a pointer that only passes through', () => {
    render(<Panel />);
    fireEvent.pointerOver(screen.getByTestId('item'), { pointerType: 'mouse' });
    advance(100);
    fireEvent.pointerLeave(screen.getByTestId('panel'), { pointerType: 'mouse' });
    advance(PEEK_OPEN_DELAY_MS);
    expect(peekState()).toBe('false');
  });

  it('does not peek from the toggle handle, and the handle pins the panel', () => {
    render(<Panel />);
    fireEvent.pointerOver(screen.getByTestId('handle'), { pointerType: 'mouse' });
    advance(PEEK_OPEN_DELAY_MS * 2);
    expect(peekState()).toBe('false');

    fireEvent.pointerOver(screen.getByTestId('item'), { pointerType: 'mouse' });
    advance(PEEK_OPEN_DELAY_MS);
    expect(peekState()).toBe('true');
    fireEvent.click(screen.getByTestId('handle'));
    expect(screen.getByTestId('collapsed').textContent).toBe('false');
    expect(peekState()).toBe('false');
  });

  it('never peeks for touch input', () => {
    render(<Panel />);
    fireEvent.pointerOver(screen.getByTestId('item'), { pointerType: 'touch' });
    advance(PEEK_OPEN_DELAY_MS * 2);
    expect(peekState()).toBe('false');
  });

  it('closes on Escape', () => {
    render(<Panel />);
    fireEvent.pointerOver(screen.getByTestId('item'), { pointerType: 'mouse' });
    advance(PEEK_OPEN_DELAY_MS);
    expect(peekState()).toBe('true');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(peekState()).toBe('false');
  });

  it('stays open while a dialog is open', () => {
    render(<Panel />);
    fireEvent.pointerOver(screen.getByTestId('item'), { pointerType: 'mouse' });
    advance(PEEK_OPEN_DELAY_MS);
    const dialog = document.createElement('div');
    dialog.className = 'cds--modal is-visible';
    document.body.appendChild(dialog);
    fireEvent.pointerLeave(screen.getByTestId('panel'), { pointerType: 'mouse' });
    advance(PEEK_CLOSE_DELAY_MS * 3);
    expect(peekState()).toBe('true');
    dialog.remove();
    // Focus handed back to the launcher inside the panel must not keep it open.
    fireEvent.focusIn(screen.getByTestId('item'));
    advance(PEEK_CLOSE_DELAY_MS);
    expect(peekState()).toBe('false');
  });

  it('closes when a dialog inside the panel goes away without a pointer leave', () => {
    render(<Panel />);
    fireEvent.pointerOver(screen.getByTestId('item'), { pointerType: 'mouse' });
    advance(PEEK_OPEN_DELAY_MS);
    const dialog = document.createElement('div');
    dialog.className = 'cds--modal is-visible';
    screen.getByTestId('panel').appendChild(dialog);
    // Pointer over the dialog (a DOM child of the panel) counts as outside.
    fireEvent.pointerOver(dialog, { pointerType: 'mouse' });
    advance(PEEK_CLOSE_DELAY_MS * 3);
    expect(peekState()).toBe('true');
    dialog.remove();
    fireEvent.pointerOver(document.body, { pointerType: 'mouse' });
    advance(PEEK_CLOSE_DELAY_MS);
    expect(peekState()).toBe('false');
  });
});
