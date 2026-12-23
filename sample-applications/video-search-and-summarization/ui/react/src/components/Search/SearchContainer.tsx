// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { FC } from 'react';
import SearchContent from './SearchContent';

// The query list and its loading live in the app sidebar, which is shown on every page.
export const SearchMainContainer: FC = () => <SearchContent />;

export default SearchMainContainer;
