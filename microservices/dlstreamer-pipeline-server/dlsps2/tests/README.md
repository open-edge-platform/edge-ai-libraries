<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# DLSPS 2.0 tests

| Suite | What it tests | Runs | Needs | Details |
|-------|---------------|------|-------|---------|
| [`unit/`](unit/README.md) | The source in `src/`, with GStreamer workers, OpenVINO and the managers replaced by fakes or mocks | Inside the dlsps2 image | Docker and the image | [unit/README.md](unit/README.md) |
| [`functional/`](functional/README.md) | A deployed server through its REST API, with real GStreamer and DL Streamer pipelines | On the host, against the running server | The compose stack, Python with `pytest` and `httpx` | [functional/README.md](functional/README.md) |

## Running

```bash
make test          # unit tests
make coverage      # unit tests with a coverage report in /tmp/htmlcov-dlsps2
make lint          # pylint (errors only) on src and tests

cd docker
docker compose --env-file .env --env-file .env.metrics -f docker-compose.yml -f docker-compose.test.yml up -d --wait
cd ..
make test-functional PYTHON=/path/to/venv/bin/python
```

CI runs both suites in
[`dlsps2-build-scans-pr-workflow.yaml`](../../../../.github/workflows/dlsps2-build-scans-pr-workflow.yaml) on
Ubuntu 24.04 and 26.04 runners. All functional tests, including the metrics export tests, run in one step
against one stack with Metrics Manager.

## Statistics

Measured on 2026-12-17 with the `dlsps2.0` image.

| Suite | Test files | Tests | Result |
|-------|-----------:|------:|--------|
| Unit | 23 | 469 | 469 passed |
| Functional | 10 | 76 | 76 passed |

Coverage of `src/` by the unit tests (`make coverage`). The functional tests run against a server in a
container, so their coverage is not measured.

| Package | Statements | Missed | Coverage |
|---------|-----------:|-------:|---------:|
| `src/api` | 173 | 9 | 95% |
| `src/api/routers` | 215 | 4 | 98% |
| `src/config` | 294 | 16 | 95% |
| `src/core` | 1982 | 393 | 80% |
| **Total** | **2664** | **422** | **84%** |

To refresh the numbers:

```bash
make coverage                                        # test count and coverage of the unit tests
make test-functional PYTHON=/path/to/venv/bin/python # result of the functional tests
```
