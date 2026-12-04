# Copyright (C) 2025 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

# Multi-stage build: Build stage
FROM python:3.11-slim AS builder

# Set environment variables for PythonAdd commentMore actions
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    NLTK_DATA="/opt/share/nltk_data"

RUN apt-get update && apt-get upgrade -y && apt-get clean && rm -rf /var/lib/apt/lists/*

# Upgrade pip setuptools and wheel to fix vulns
RUN /usr/local/bin/pip install --upgrade --no-cache-dir pip==26.1.2 setuptools wheel poetry

WORKDIR /app

# Copy the application code
COPY pyproject.toml ./
RUN poetry config virtualenvs.create false \
    && poetry install --only=main --no-root \
    && poetry cache clear pypi --all

# Set only when building behind a proxy: --build-arg NLTK_ALLOW_PROXIED_URLOPEN=1
ARG NLTK_ALLOW_PROXIED_URLOPEN

# The nltk.downloader CLI exits 0 on failed downloads, so use the API and verify with data.find
RUN python -c "import nltk; \
[nltk.download(p, download_dir='/opt/share/nltk_data', raise_on_error=True) for p in ('stopwords', 'punkt_tab')]; \
nltk.data.find('corpora/stopwords'); nltk.data.find('tokenizers/punkt_tab')"

FROM python:3.11-slim AS runtime

# Set environment variables
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME="/home/appuser" \
    PYTHONPATH="/app" \
    NLTK_DATA="/opt/share/nltk_data"

# Install only runtime system dependenciesAdd commentMore actions
RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends \
    # Required for document processing
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* \
    && rm -rf /tmp/* \
    && rm -rf /var/tmp/*

# Create non-root userAdd commentMore actions
RUN groupadd -g 1001 appuser \
    && useradd -r -m -s /bin/bash -u 1001 -g 1001 appuser \
    && mkdir -p $HOME/.cache/huggingface \
    && chown -R appuser:appuser $HOME

# Copy Python packages from builder stageAdd commentMore actions
COPY --from=builder /opt/share/nltk_data /opt/share/nltk_data
COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

# Upgrade vulnerable build-time packages to patched versions
RUN /usr/local/bin/pip install --upgrade --no-cache-dir pip==26.1.2 setuptools wheel jaraco.context

# Set working directory
WORKDIR /app

# Copy application code
COPY --chown=appuser:appuser app ./app
COPY --chown=appuser:appuser ui ./ui

# Set ownership for nltk_data
RUN chown -R appuser:appuser /opt/share/nltk_data

# Switch to non-root user
USER appuser

# Expose the port the app runs on
EXPOSE 8000

# Command to run the application
CMD uvicorn app.server:app --host 0.0.0.0 --port 8000
