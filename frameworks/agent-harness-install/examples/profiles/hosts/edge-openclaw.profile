# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
version=1
# An OpenClaw host: an empty value drops the base Jaeger backend (back to the
# local store), which is what allows recording prompt previews.
HARNESS_AGENT=openclaw
HARNESS_OBS_BACKEND=
HARNESS_OBS_CONTENT=preview
