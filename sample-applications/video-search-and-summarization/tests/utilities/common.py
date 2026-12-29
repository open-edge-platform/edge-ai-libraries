# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import json
import os

from utilities.logs import TESTS_DIR


def resolve_path(path):
    """Resolve a path relative to the tests/ directory unless already absolute."""
    return path if os.path.isabs(path) else os.path.join(TESTS_DIR, path)


def get_json_data(filename):
    with open(resolve_path(filename), encoding="utf-8-sig") as json_file:
        return json.load(json_file)

