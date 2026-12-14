# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

from calc import divide


def test_divide_float():
    assert divide(5, 2) == 2.5  # nosec B101 # test assertion, not a production security check
