# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import os
import re
import shutil
import subprocess  # nosec B404 - fixed argv, no shell

from utilities.logs import logger


# Same scope as the Makefile `logs` target: compose project in <app>/docker, or vss-* names.
_COMPOSE_DIR = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", "..", "docker"))
_VSS_FILTERS = (f"label=com.docker.compose.project.working_dir={_COMPOSE_DIR}", "name=vss-")


def _vss_container_names(docker):
    names = set()
    for flt in _VSS_FILTERS:
        result = subprocess.run(  # nosec B603
            [docker, "ps", "-a", "--filter", flt, "--format", "{{.Names}}"],
            capture_output=True, text=True, check=False, timeout=60,
        )
        names.update(result.stdout.split())
    return sorted(names)


def _safe(name):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name)[:120]


def save_container_logs(destination, label, tail=2000):
    """Write ``docker logs`` for the VSS containers into ``destination/<label>/``. Best effort."""
    docker = shutil.which("docker")
    if not docker:
        logger.warning("docker not found; container logs not saved.")
        return None
    out_dir = os.path.join(destination, _safe(label))
    try:
        os.makedirs(out_dir, exist_ok=True)
        names = _vss_container_names(docker)
        for name in names:
            logs = subprocess.run(  # nosec B603
                [docker, "logs", "--tail", str(tail), name],
                capture_output=True, text=True, check=False, timeout=120,
            )
            with open(os.path.join(out_dir, f"{_safe(name)}.log"), "w", encoding="utf-8") as handle:
                handle.write(logs.stdout)
                handle.write(logs.stderr)
        logger.info(f"Saved logs of {len(names)} containers to {out_dir}")
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning(f"Could not save container logs: {exc}")
        return None
    return out_dir
