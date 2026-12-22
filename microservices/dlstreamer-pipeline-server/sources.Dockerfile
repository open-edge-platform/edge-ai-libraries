# -------- Stage 1: Ubuntu 22.04 Sources --------
FROM intel/dlstreamer-pipeline-server:2026.3.0-ubuntu22 AS ubuntu22-builder
LABEL stage="ubuntu22"

USER root

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    git wget ca-certificates gnupg2 software-properties-common

# Package list is queried live from the installed image instead of a committed
# snapshot, so it can never drift from what the runtime image actually ships.
RUN sed -Ei 's/^# deb-src /deb-src /' /etc/apt/sources.list && \
    apt-get update && \
    mkdir -p /sources/ubuntu22 && cd /sources/ubuntu22 && \
    for package in $(dpkg-query -W -f='${Package}\n'); do \
        if grep -lq GPL /usr/share/doc/${package}/copyright 2>/dev/null; then \
            apt-get source -q --download-only "$package" || true; \
        fi \
    done

# -------- Stage 2: Ubuntu 24.04 Sources --------
FROM intel/dlstreamer-pipeline-server:2026.3.0-ubuntu24 AS ubuntu24-builder
LABEL stage="ubuntu24"

USER root

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    git wget ca-certificates gnupg2 software-properties-common

RUN echo "deb-src http://archive.ubuntu.com/ubuntu noble main restricted universe multiverse" >> /etc/apt/sources.list && \
    echo "deb-src http://archive.ubuntu.com/ubuntu noble-updates main restricted universe multiverse" >> /etc/apt/sources.list && \
    echo "deb-src http://archive.ubuntu.com/ubuntu noble-security main restricted universe multiverse" >> /etc/apt/sources.list && \
    apt-get update && \
    mkdir -p /sources/ubuntu24 && cd /sources/ubuntu24 && \
    for package in $(dpkg-query -W -f='${Package}\n'); do \
        if grep -lq GPL /usr/share/doc/${package}/copyright 2>/dev/null; then \
            apt-get source -q --download-only "$package" || true; \
        fi \
    done

# -------- Stage 3: Ubuntu 26.04 Sources --------
FROM intel/dlstreamer-pipeline-server:2026.3.0-ubuntu26 AS ubuntu26-builder
LABEL stage="ubuntu26"

USER root

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    git wget ca-certificates gnupg2 software-properties-common

RUN echo "deb-src http://archive.ubuntu.com/ubuntu resolute main restricted universe multiverse" >> /etc/apt/sources.list && \
    echo "deb-src http://archive.ubuntu.com/ubuntu resolute-updates main restricted universe multiverse" >> /etc/apt/sources.list && \
    echo "deb-src http://archive.ubuntu.com/ubuntu resolute-security main restricted universe multiverse" >> /etc/apt/sources.list && \
    apt-get update && \
    mkdir -p /sources/ubuntu26 && cd /sources/ubuntu26 && \
    for package in $(dpkg-query -W -f='${Package}\n'); do \
        if grep -lq GPL /usr/share/doc/${package}/copyright 2>/dev/null; then \
            apt-get source -q --download-only "$package" || true; \
        fi \
    done

# -------- Stage 4: GitHub Source Cloning --------
FROM ubuntu:22.04 AS github-cloner

USER root

ENV DEBIAN_FRONTEND=noninteractive

ARG UBUNTU_COPYLEFT_DEPS=""
ARG PYTHON_COPYLEFT_DEPS="https://git.launchpad.net/launchpadlib \
                          https://github.com/GNOME/pygobject \
                          https://github.com/FreeOpcUa/opcua-asyncio \
                          https://github.com/Lucretiel/autocommand \
                          https://github.com/certifi/python-certifi \
                          https://git.launchpad.net/wadllib \
                          https://git.launchpad.net/ubuntu/+source/python-apt \
                          https://git.launchpad.net/lazr.restfulclient \
                          https://git.launchpad.net/lazr.uri"
ARG PYTHON_NO_REPO_SOURCE="https://files.pythonhosted.org/packages/32/12/0409b3992c9a023d1521d9352d4c41bb1d43684ccb82899e716103e2bd88/bubblewrap-1.2.0.zip"

RUN apt-get update && apt-get install -y --no-install-recommends \
    git wget unzip ca-certificates

WORKDIR /github-sources

RUN mkdir -p Ubuntu_Deb && cd Ubuntu_Deb && \
    for f in `echo $UBUNTU_COPYLEFT_DEPS | xargs -n1`; do \
        git clone --depth=1 "$f" && cd "$(basename "$f")" && rm -rf .git && cd ..; \
    done

RUN mkdir -p Python && cd Python && \
    for f in `echo $PYTHON_COPYLEFT_DEPS | xargs -n1`; do \
        git clone --depth=1 "$f" && cd "$(basename "$f")" && rm -rf .git && cd ..; \
    done && \
    if [ ! -z "$PYTHON_NO_REPO_SOURCE" ]; then \
        wget "$PYTHON_NO_REPO_SOURCE"; \
    fi

# -------- Final Stage --------
FROM ubuntu:22.04 AS final

LABEL description="Final image containing all third-party sources from Ubuntu and GitHub for the dlstreamer-pipeline-server microservice"

USER root

# Create non-root user
RUN useradd -ms /bin/bash sourceuser

# Install tools and adjust permissions
RUN apt-get update && apt-get install --no-install-recommends -y tree && \
    apt clean && \
    rm -rf /var/lib/apt/lists/* && \
    mkdir -p /opt && chown -R sourceuser:sourceuser /opt

# Copy sources
COPY --from=ubuntu22-builder /sources/ubuntu22 /opt/sources/ubuntu22
COPY --from=ubuntu24-builder /sources/ubuntu24 /opt/sources/ubuntu24
COPY --from=ubuntu26-builder /sources/ubuntu26 /opt/sources/ubuntu26
COPY --from=github-cloner /github-sources /opt/github-sources

# Fix ownership post-copy
RUN chown -R sourceuser:sourceuser /opt

USER sourceuser

WORKDIR /opt
CMD ["tree"]

