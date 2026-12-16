# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import os
import shutil
import socket
import subprocess  # nosec B404 - fixed argv, no shell
import time

import pytest
import requests

from utilities import common
from utilities.api_client import APIClient
from utilities.containers import save_container_logs
from utilities.logs import TESTS_DIR, logger
from utilities.video import CLIP_DURATION_SEC, fetch_sample_video, make_clip

REPORTS_DIR = os.environ.get("VSS_REPORT_DIR") or os.path.join(TESTS_DIR, "reports")
CONTAINER_LOG_DIR = os.path.join(REPORTS_DIR, "container-logs")
RTSP_COMPOSE = os.path.join(TESTS_DIR, "docker", "compose.rtsp.yaml")
AREA_MARKERS = {"infra", "summary", "search", "streams", "frames", "negative"}

# One summary configuration for every test: 60 s clip -> 2 chunks of 4 frames.
CHUNK_DURATION_SEC = 30
FRAMES_PER_CHUNK = 4
EXPECTED_CHUNKS = CLIP_DURATION_SEC // CHUNK_DURATION_SEC


def _default_host():
    if os.getenv("VSS_BASE_URL"):
        return os.environ["VSS_BASE_URL"].rstrip("/")
    return f"http://{os.getenv('HOST_IP', 'localhost')}:{os.getenv('APP_HOST_PORT', '12345')}"


def _reachable_host_ip():
    """Host address the VSS containers can reach (they cannot use 'localhost')."""
    host_ip = os.getenv("HOST_IP", "")
    if host_ip and host_ip not in ("localhost", "127.0.0.1"):
        return host_ip
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))  # no packets are sent for UDP connect
        return probe.getsockname()[0]
    finally:
        probe.close()


def pytest_addoption(parser):
    parser.addoption("--host", action="store", default=_default_host(),
                     help="VSS gateway base URL (default: VSS_BASE_URL or http://$HOST_IP:$APP_HOST_PORT).")
    parser.addoption("--ready-timeout", action="store", type=int,
                     default=int(os.getenv("VSS_READY_TIMEOUT", "300")),
                     help="Seconds to wait for /manager/health before failing.")
    parser.addoption("--rtsp-base", action="store", default=os.getenv("RTSP_BASE_URL"),
                     help="Base URL of the test RTSP server (default: rtsp://$HOST_IP:8554).")
    parser.addoption("--manage-rtsp", action="store_true", default=os.getenv("MANAGE_RTSP", "yes") == "yes",
                     help="Start/stop tests/docker/compose.rtsp.yaml for stream tests.")


def pytest_generate_tests(metafunc):
    """Parametrize ``data`` from testdata/<module>.json[<function name>]; add JSON-declared markers."""
    if "data" not in metafunc.fixturenames:
        return
    module_name = os.path.splitext(os.path.basename(metafunc.module.__file__))[0]
    cases = common.get_json_data(f"testdata/{module_name}.json").get(metafunc.function.__name__, [])
    params = []
    for i, case in enumerate(cases):
        marks = [getattr(pytest.mark, m) for m in case.get("MARKERS", [])]
        params.append(pytest.param(case, id=str(i), marks=marks))
    metafunc.parametrize("data", params)


@pytest.fixture
def testdata(record_property, data):
    record_property("Scenario", data.get("SCENARIO", "No scenario"))
    record_property("Test_Description", data.get("DESCRIPTION", "No Description"))
    return data


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if report.failed and report.when in ("setup", "call"):
        item.session.vss_failed = True
        # Capture once per failing test so logs match the failure moment.
        save_container_logs(CONTAINER_LOG_DIR, item.name)
        _write_failure_details(item, report, call)


def _write_failure_details(item, report, call):
    """Append description and failure details of a failed test to test-case_failure_details.txt."""
    data = getattr(item, "callspec", None)
    data = data.params.get("data", {}) if data else {}
    test_data = data.get("TEST_DATA") or {}
    steps = test_data.get("steps") if isinstance(test_data, dict) else None
    lines = [
        "=" * 80,
        f"Test        : {item.nodeid}",
        f"Phase       : {report.when}",
        f"Description : {data.get('DESCRIPTION', 'N/A')}",
        f"Scenario    : {data.get('SCENARIO', 'N/A')}",
        f"Type/Method : {data.get('TEST_TYPE', 'N/A')} / {data.get('METHOD', 'N/A')}",
        f"Expected    : {data.get('EXPECTED_RESULT', 'N/A')}",
        f"Markers     : {', '.join(data.get('MARKERS', [])) or 'N/A'}",
        f"Duration    : {report.duration:.2f}s",
        f"Timestamp   : {time.strftime('%Y-%m-%d %H:%M:%S')}",
    ]
    if steps:
        lines.append("Steps       :")
        lines += [
            f"  {i}. {s.get('method', '')} {s.get('resource', 'STREAMS')}{s.get('path', '')} "
            f"(expected {s.get('expected_status', 'n/a')})"
            for i, s in enumerate(steps, 1)
        ]
    error = call.excinfo.exconly() if call.excinfo else str(report.longrepr)
    lines += ["Error       :", error, "Container logs: " + CONTAINER_LOG_DIR, ""]
    os.makedirs(REPORTS_DIR, exist_ok=True)
    with open(os.path.join(REPORTS_DIR, "test-case_failure_details.txt"), "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def pytest_collection_modifyitems(items):
    for item in items:
        if not AREA_MARKERS.intersection(m.name for m in item.iter_markers()):
            raise pytest.UsageError(f"{item.nodeid} has no area marker ({sorted(AREA_MARKERS)}).")


@pytest.fixture(scope="session")
def execution_setup(pytestconfig):
    env_details = common.get_json_data("configurations/hosts.json")
    return {"HOST": pytestconfig.getoption("host").rstrip("/"), "API_ENDPOINTS": env_details["API_ENDPOINTS"]}


@pytest.fixture(scope="session")
def api():
    return APIClient()


@pytest.fixture(scope="session")
def vss_ready(pytestconfig, execution_setup):
    """Wait for the gateway health endpoint; fail with a clear message on timeout."""
    timeout = pytestconfig.getoption("--ready-timeout")
    url = execution_setup["HOST"] + execution_setup["API_ENDPOINTS"]["HEALTH"]
    must_end = time.time() + timeout
    last = "no response"
    while time.time() < must_end:
        try:
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                return True
            last = f"HTTP {response.status_code}"
        except requests.exceptions.RequestException as exc:
            last = type(exc).__name__
        time.sleep(10)
    pytest.fail(f"VSS did not become healthy at {url} within {timeout}s (last: {last}).", pytrace=False)


@pytest.fixture(scope="session")
def clip_path(tmp_path_factory):
    """60-second clip (video + audio) generated from the open-source ParkingVideo.mp4."""
    dest = tmp_path_factory.mktemp("clip") / "parking-60s.mp4"
    return str(make_clip(fetch_sample_video(), dest))


@pytest.fixture(scope="session")
def summary_payload():
    return {
        "title": "parking-60s.mp4",
        "evam": {"evamPipeline": "object_detection"},
        "audio": {"audioModel": os.getenv("ASR_MODEL", "whisper-base")},
        "sampling": {
            "chunkDuration": CHUNK_DURATION_SEC,
            "samplingFrame": FRAMES_PER_CHUNK,
            "frameOverlap": 0,
            "multiFrame": FRAMES_PER_CHUNK,
        },
        "prompts": {
            "framePrompt": "Describe the vehicles and objects visible in these frames.",
            "summaryMapPrompt": "Summarize these video segment descriptions in a few sentences:\n\n%data%\n",
            "summaryReducePrompt": "Combine these summaries into one short narrative:\n\n%data%\n",
            "summarySinglePrompt": "Condense this video summary into a short paragraph:\n\n%data%\n",
        },
    }


@pytest.fixture(scope="session")
def uploaded_video(vss_ready, api, execution_setup, clip_path):
    return api.upload_video_file(execution_setup, clip_path)


@pytest.fixture(scope="session")
def shared_summary(api, execution_setup, uploaded_video, summary_payload):
    """The single summary run every summary test inspects. Returns (summary_id, final_state)."""
    summary_id = api.start_video_summarization(execution_setup, summary_payload, uploaded_video)
    state = api.wait_for_video_summary_complete(execution_setup, summary_id)
    return summary_id, state


@pytest.fixture(scope="session")
def shared_search_ingest(vss_ready, api, execution_setup, uploaded_video):
    """The single embedding ingest every search test queries."""
    status = api.embedding_video_file(execution_setup, uploaded_video)
    assert status in (200, 201, 202), f"Embedding creation for {uploaded_video} returned HTTP {status}"
    # GET /search lists results of earlier queries, so one query is needed to surface the video.
    query_status, query_id = api.search_video_embedding(execution_setup, {"query": "car"})
    assert query_status == 201 and query_id, f"Initial search query returned HTTP {query_status}, queryId={query_id}"
    api.wait_for_video_in_search_results(execution_setup, query_id, uploaded_video, timeout=120)
    return uploaded_video


@pytest.fixture(scope="session")
def rtsp_base(pytestconfig):
    """Start the test-only RTSP server (mediamtx + ffmpeg) next to VSS; yield its base URL."""
    base = pytestconfig.getoption("--rtsp-base") or f"rtsp://{_reachable_host_ip()}:8554"
    manage = pytestconfig.getoption("--manage-rtsp")
    docker = shutil.which("docker")
    if manage:
        if not docker:
            pytest.fail("docker is required to start the test RTSP server.", pytrace=False)
        fetch_sample_video()
        result = subprocess.run(  # nosec B603
            [docker, "compose", "-f", RTSP_COMPOSE, "up", "-d", "--wait"],
            capture_output=True, text=True, check=False, timeout=300,
        )
        if result.returncode != 0:
            pytest.fail(f"RTSP server failed to start: {result.stderr.strip()}", pytrace=False)
        time.sleep(5)  # let ffmpeg publish /fall and /fall2
    yield base
    if manage and docker:
        subprocess.run([docker, "compose", "-f", RTSP_COMPOSE, "down", "-v"],  # nosec B603
                       capture_output=True, check=False, timeout=120)


def pytest_sessionfinish(session):
    if getattr(session, "vss_failed", False):
        logger.info(f"Failures detected; container logs are in {CONTAINER_LOG_DIR}")
