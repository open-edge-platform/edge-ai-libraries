// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { Provider } from 'react-redux';

import './index.scss';
import App from './App.tsx';
import store from './redux/store.ts';
import { reloadOnStaleBuild } from './utils/staleBuild.ts';
import { applyTheme, getStoredTheme } from './utils/theme.ts';

// Apply the saved theme before the first paint to avoid a light/dark flash.
applyTheme(getStoredTheme());
reloadOnStaleBuild();

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <Provider store={store}>
      <App />
    </Provider>
  </StrictMode>,
);
