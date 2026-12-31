#!/bin/bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

# The exporter requirements support Python 3.12. Keep this environment separate
# from any existing venv, which may use an incompatible Python version.
if [ ! -d "venv-py312" ]; then
    python3.12 -m venv venv-py312 || return 1 2>/dev/null || exit 1
fi

source venv-py312/bin/activate

# Setup OpenTelemetry and OpenLit Configurations 
export OTEL_SERVICE_NAME=document-summarization
export OTEL_SERVICE_ENV=development
export OTEL_SERVICE_VERSION=1.0.0 

# Setup no_proxy
export no_proxy=${no_proxy},ovms-service,docsum-api,docsum-ui,localhost

# Setup the OVMS configuration
export WEIGHT_FORMAT=int8
export TARGET_DEVICE="${TARGET_DEVICE:-CPU}"

# Set Hugging Face cache directory to a local, writable path
export HF_HOME="$PWD/.hf_cache"
mkdir -p "$HF_HOME"

# Install requirements for model export
python -m pip install "jinja2==3.1.6" "torch>=2.15,<2.16" -r https://raw.githubusercontent.com/openvinotoolkit/model_server/refs/heads/releases/2026/5/demos/common/export_models/requirements.txt || {
    echo "Failed to install model-export requirements; check Python 3.12 and network access." >&2
    return 1 2>/dev/null || exit 1
}


curl https://raw.githubusercontent.com/openvinotoolkit/model_server/refs/heads/releases/2026/5/demos/common/export_models/export_model.py -o export_model.py
mkdir -p "$VOLUME_OVMS/models"
python3 export_model.py text_generation --source_model "$LLM_MODEL" --weight-format "$WEIGHT_FORMAT" --config_file_path "$VOLUME_OVMS/models/config.json" --model_repository_path "$VOLUME_OVMS/models" --target_device "$TARGET_DEVICE"
