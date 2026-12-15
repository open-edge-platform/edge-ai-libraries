// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { render, fireEvent } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import '@testing-library/jest-dom/vitest';
import { I18nextProvider } from 'react-i18next';

import SidePanel from '../components/Videos/SidePanel.tsx';
import i18n from '../utils/i18n';

const renderPanel = (onClose: () => void, locked = false) =>
  render(
    <I18nextProvider i18n={i18n}>
      <SidePanel open title='Upload videos' onClose={onClose} locked={locked}>
        <button type='button'>Start</button>
      </SidePanel>
    </I18nextProvider>,
  );

describe('SidePanel', () => {
  it('closes on Escape even when focus has left the panel', () => {
    const onClose = vi.fn();
    renderPanel(onClose);
    (document.activeElement as HTMLElement | null)?.blur();
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('ignores Escape while locked or when a modal is open on top', () => {
    const onClose = vi.fn();
    const { unmount } = renderPanel(onClose, true);
    fireEvent.keyDown(document.body, { key: 'Escape' });
    unmount();

    renderPanel(onClose);
    const modal = document.createElement('div');
    modal.className = 'cds--modal is-visible';
    document.body.appendChild(modal);
    fireEvent.keyDown(document.body, { key: 'Escape' });
    modal.remove();
    expect(onClose).not.toHaveBeenCalled();
  });
});
