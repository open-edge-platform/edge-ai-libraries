# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
version=1
# Base profile shared by every host in the fleet; hosts/*.profile override it.
HARNESS_AGENT=hermes
HARNESS_HF_MODEL=Qwen/Qwen3-8B
HARNESS_MODEL_PRECISION=int4
# Enable telemetry at the end of the install, with a managed Jaeger for traces.
HARNESS_OBS_ENABLE=1
HARNESS_OBS_BACKEND=jaeger
