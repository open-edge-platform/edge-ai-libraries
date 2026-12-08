<!-- SPDX-FileCopyrightText: (C) 2026 Intel Corporation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# ViPPET 2027.0

## Upgrade notes

The database is now migrated automatically at startup, so data from 2026.3 is
kept and deleting `shared/db` after an upgrade is no longer needed. A database
that cannot be migrated is moved to `shared/db/app.db.bak-*` and recreated.
