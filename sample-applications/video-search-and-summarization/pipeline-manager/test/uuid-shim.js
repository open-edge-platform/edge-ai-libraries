// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

// uuid v14 ships ESM only, which Jest's CommonJS runtime cannot require.
// Tests map `uuid` here instead; specs can still override it with jest.mock.
const { randomUUID } = require('crypto');

module.exports = { v4: () => randomUUID() };
