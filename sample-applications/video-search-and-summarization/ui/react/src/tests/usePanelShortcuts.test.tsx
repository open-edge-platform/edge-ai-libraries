// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { configureStore } from '@reduxjs/toolkit';
import { fireEvent, render } from '@testing-library/react';
import { Provider } from 'react-redux';
import { describe, expect, it } from 'vitest';
import { usePanelShortcuts } from '../hooks/usePanelShortcuts';
import { UIReducer, initialState } from '../redux/ui/ui.slice';

const Harness = () => {
  usePanelShortcuts();
  return <input data-testid='field' />;
};

const setup = () => {
  const store = configureStore({
    reducer: { ui: UIReducer },
    preloadedState: { ui: { ...initialState, sidebarCollapsed: false, railOpen: true } },
  });
  const view = render(
    <Provider store={store}>
      <Harness />
    </Provider>,
  );
  return { store, field: view.getByTestId('field') };
};

describe('usePanelShortcuts', () => {
  it('toggles the sidebar with Ctrl+B and the right panel with Ctrl+Alt+B', () => {
    const { store } = setup();

    fireEvent.keyDown(window, { code: 'KeyB', key: 'b', ctrlKey: true });
    expect(store.getState().ui.sidebarCollapsed).toBe(true);
    expect(store.getState().ui.railOpen).toBe(true);

    fireEvent.keyDown(window, { code: 'KeyB', key: 'b', ctrlKey: true, altKey: true });
    expect(store.getState().ui.railOpen).toBe(false);
    expect(store.getState().ui.sidebarCollapsed).toBe(true);
  });

  it('ignores other combinations and AltGr-style input in text fields', () => {
    const { store, field } = setup();

    fireEvent.keyDown(window, { code: 'KeyB', key: 'b' });
    fireEvent.keyDown(window, { code: 'KeyB', key: 'B', ctrlKey: true, shiftKey: true });
    fireEvent.keyDown(field, { code: 'KeyB', key: 'b', ctrlKey: true, altKey: true });
    expect(store.getState().ui.sidebarCollapsed).toBe(false);
    expect(store.getState().ui.railOpen).toBe(true);

    fireEvent.keyDown(field, { code: 'KeyB', key: 'b', ctrlKey: true });
    expect(store.getState().ui.sidebarCollapsed).toBe(true);
  });
});
