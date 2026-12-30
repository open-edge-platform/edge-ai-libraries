// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { createContext } from 'react';

/**
 * Element in the Videos page header where the active tab renders its primary
 * actions. Null when a tab is rendered outside the page; the tab then keeps the
 * actions in its own toolbar.
 */
export const VideosHeaderSlot = createContext<HTMLElement | null>(null);
