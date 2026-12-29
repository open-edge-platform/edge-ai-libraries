# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import inspect
import os
import time
import uuid

import requests

from utilities import common
from utilities.logs import logger

SUMMARY_TIMEOUT_SEC = int(os.getenv("VSS_SUMMARY_WAIT_TIMEOUT_SEC", "900"))
EMBEDDING_TIMEOUT_SEC = int(os.getenv("VSS_EMBEDDING_TIMEOUT_SEC", "600"))
SEARCH_WAIT_TIMEOUT_SEC = int(os.getenv("VSS_SEARCH_WAIT_TIMEOUT_SEC", "60"))
STREAM_SETTLE_SEC = int(os.getenv("VSS_STREAM_SETTLE_SEC", "60"))
UPLOAD_TIMEOUT_SEC = int(os.getenv("VSS_UPLOAD_TIMEOUT_SEC", "120"))


class APIError(AssertionError):
    """A VSS API call or wait failed; the message states what was being done."""


class APIClient:
    """HTTP helpers for the VSS Pipeline Manager API (served under /manager).

    No call is retried. Every wait has a time limit and raises ``APIError``
    with the last observed state when the limit is reached.
    """

    headers = {"Content-Type": "application/json"}

    def get(self, url, params=None):
        response = requests.get(url=url, params=params, headers=self.headers, timeout=30)
        logger.info(f"Request from {inspect.stack()[1][3]} completed with status code: {response.status_code}.")
        return response

    def post(self, url, request_payload=None, stream=False, params=None, files=None, timeout=30):
        response = requests.post(
            url=url, stream=stream, params=params, files=files, timeout=timeout, json=request_payload or {}
        )
        logger.info(f"Request from {inspect.stack()[1][3]} completed with status code: {response.status_code}.")
        return response

    def patch(self, url, request_payload=None, params=None):
        response = requests.patch(
            url=url, params=params, headers=self.headers, timeout=30, json=request_payload or {}
        )
        logger.info(f"Request from {inspect.stack()[1][3]} completed with status code: {response.status_code}.")
        return response

    def delete(self, url, params=None, request_payload=None):
        response = requests.delete(
            url=url, params=params, headers=self.headers, timeout=30, json=request_payload
        )
        logger.info(f"Request from {inspect.stack()[1][3]} completed with status code: {response.status_code}.")
        return response

    @staticmethod
    def endpoint(execution_setup, name):
        return execution_setup["HOST"] + execution_setup["API_ENDPOINTS"][name]

    def upload_video_response(self, execution_setup, filepath):
        """POST a file to /videos and return the raw response (used by negative tests)."""
        path = common.resolve_path(filepath)
        with open(path, "rb") as handle:
            files = [("video", (os.path.basename(path), handle, "application/octet-stream"))]
            return requests.post(
                self.endpoint(execution_setup, "UPLOAD"), files=files, timeout=UPLOAD_TIMEOUT_SEC
            )

    def upload_video_file(self, execution_setup, filepath):
        """Upload a video once and return its videoId."""
        response = self.upload_video_response(execution_setup, filepath)
        if response.status_code not in (200, 201):
            raise APIError(f"Video upload of {filepath} failed with {response.status_code}: {response.text}")
        video_id = response.json().get("videoId")
        if not video_id:
            raise APIError(f"Video upload of {filepath} returned no videoId: {response.text}")
        logger.info(f"Video upload complete. Video ID: {video_id}")
        return video_id

    def start_video_summarization(self, execution_setup, payload, video_id):
        body = dict(payload, videoId=video_id)
        response = self.post(self.endpoint(execution_setup, "SUMMARY"), request_payload=body)
        if response.status_code not in (200, 201, 202):
            raise APIError(f"Starting summary for {video_id} failed with {response.status_code}: {response.text}")
        summary_id = response.json().get("summaryPipelineId")
        if not summary_id:
            raise APIError(f"Summary request for {video_id} returned no summaryPipelineId: {response.text}")
        logger.info(f"Video summarization started. Summary ID: {summary_id}")
        return summary_id

    def wait_for_video_summary_complete(self, execution_setup, summary_id, timeout_sec=None):
        """Poll the summary state until complete; return the final state dict."""
        timeout_sec = timeout_sec or SUMMARY_TIMEOUT_SEC
        url = self.endpoint(execution_setup, "STATES") + f"/{summary_id}"
        must_end = time.time() + timeout_sec
        last_state = None
        while time.time() < must_end:
            response = requests.get(url, timeout=15)
            if response.status_code != 200:
                raise APIError(f"Summary state {summary_id} returned {response.status_code}: {response.text}")
            last_state = response.json()
            if last_state.get("videoSummaryStatus") == "complete":
                return last_state
            time.sleep(5)
        state = last_state or {}
        raise APIError(
            f"Summary {summary_id} did not complete within {timeout_sec}s; last state: "
            f"videoSummaryStatus={state.get('videoSummaryStatus')}, chunkingStatus={state.get('chunkingStatus')}, "
            f"videoChunkingStatus={state.get('videoChunkingStatus')}, frameSummaryStatus={state.get('frameSummaryStatus')}, "
            f"audioStatus={state.get('audioStatus')}, chunks={len(state.get('chunks') or [])}, "
            f"frames={len(state.get('frames') or [])}"
        )

    def embedding_video_file(self, execution_setup, video_id):
        """Create search embeddings for an uploaded video and return the status code."""
        url = self.endpoint(execution_setup, "EMBEDDING") + f"/{video_id}"
        response = self.post(url=url, timeout=EMBEDDING_TIMEOUT_SEC)
        return response.status_code

    def search_video_embedding(self, execution_setup, payload):
        """Submit a search query; return (status_code, queryId or None)."""
        response = self.post(url=self.endpoint(execution_setup, "SEARCH"), request_payload=payload)
        try:
            query_id = response.json().get("queryId")
        except (ValueError, AttributeError):
            query_id = None
        return response.status_code, query_id

    def get_search_query(self, execution_setup, query_id):
        response = self.get(url=self.endpoint(execution_setup, "SEARCH") + f"/{query_id}")
        if response.status_code != 200:
            raise APIError(f"Fetching search query {query_id} returned {response.status_code}: {response.text}")
        return response.json()

    def wait_for_video_in_search_results(self, execution_setup, query_id, video_id, timeout=None, poll_interval=5):
        """Poll only ``/search/{query_id}`` until it is idle and its results contain ``video_id``."""
        timeout = timeout or SEARCH_WAIT_TIMEOUT_SEC
        must_end = time.time() + timeout
        videos, status = [], None
        while time.time() < must_end:
            query = self.get_search_query(execution_setup, query_id)
            status = query.get("queryStatus")
            if status == "error":
                raise APIError(f"Search query {query_id} failed: {query}")
            videos = [(r.get("metadata") or {}).get("video_id", "") for r in query.get("results") or []]
            if status == "idle" and video_id in videos:
                return videos
            time.sleep(poll_interval)
        raise APIError(
            f"Video {video_id} not found in results of search query {query_id} after {timeout}s "
            f"(status={status}, saw: {sorted(set(videos))})."
        )

    @staticmethod
    def _get_by_path(obj, path):
        """Resolve a dotted path (e.g. "items.0.stream_id") against a dict/list."""
        current = obj
        for part in path.split("."):
            if isinstance(current, list):
                try:
                    current = current[int(part)]
                except (ValueError, IndexError):
                    return None
            elif isinstance(current, dict):
                current = current.get(part)
            else:
                return None
            if current is None:
                return None
        return current

    @classmethod
    def _substitute(cls, value, context):
        """Recursively replace ``{placeholder}`` tokens using values captured by earlier steps."""
        if isinstance(value, str):
            try:
                return value.format(**context)
            except (KeyError, IndexError):
                return value
        if isinstance(value, dict):
            return {k: cls._substitute(v, context) for k, v in value.items()}
        if isinstance(value, list):
            return [cls._substitute(v, context) for v in value]
        return value

    def _send(self, method, url, query, body):
        if method == "GET":
            return self.get(url, params=query)
        if method == "POST":
            return self.post(url, request_payload=body or {}, params=query)
        if method == "PATCH":
            return self.patch(url, request_payload=body or {}, params=query)
        if method == "DELETE":
            return self.delete(url, params=query, request_payload=body)
        raise ValueError(f"Unsupported live-stream step method: {method}")

    def _wait_streams_running(self, execution_setup, response):
        """Wait (bounded) for newly registered streams to reach 'running'.

        Deleting a stream before its worker started makes the live-stream service
        time out, and state filters need running streams. Not reaching 'running'
        is not an error here; the test's own assertions decide.
        """
        try:
            body = response.json()
        except ValueError:
            return
        items = body.get("items") or ([body["stream"]] if body.get("stream") else [])
        ids = [i.get("stream_id") for i in items if isinstance(i, dict) and i.get("stream_id")]
        base = self.endpoint(execution_setup, "STREAMS")
        must_end = time.time() + STREAM_SETTLE_SEC
        pending = set(ids)
        while pending and time.time() < must_end:
            for stream_id in list(pending):
                state = requests.get(f"{base}/{stream_id}", timeout=15).json().get("stream", {}).get("state")
                if state == "running":
                    pending.discard(stream_id)
            if pending:
                time.sleep(2)
        if pending:
            logger.warning(f"Streams not running after {STREAM_SETTLE_SEC}s: {sorted(pending)}")

    def run_live_stream_steps(self, execution_setup, testdata, context=None):
        """Run the ``/streams``, ``/search/query`` and ``/frames`` calls in ``TEST_DATA.steps``.

        Step keys: method, resource (STREAMS|FRAMES|SEARCH_QUERY), path, query, body,
        expected_status, expected_contains, expected_contains_any,
        expected_not_contains, save_as, wait_sec, poll_sec (bounded re-send until save_as fields exist). ``context`` seeds placeholders
        such as ``{rtsp_base}``. Returns (responses, context).
        """
        # Unique per run so tag-filtered searches never match data left by earlier runs.
        context = {"run_id": uuid.uuid4().hex[:8], **(context or {})}
        responses = []

        def _as_list(value):
            return [value] if isinstance(value, str) else (value or [])

        for step in testdata["TEST_DATA"]["steps"]:
            method = step["method"].upper()
            resource = step.get("resource", "STREAMS").upper()
            url = self.endpoint(execution_setup, resource) + self._substitute(step.get("path", ""), context)
            query = self._substitute(step.get("query"), context)
            body = self._substitute(step.get("body"), context)

            poll_end = time.time() + step.get("poll_sec", 0)
            while True:
                response = self._send(method, url, query, body)
                # Bounded poll: repeat until every save_as field is present or poll_sec elapsed.
                if not step.get("poll_sec") or time.time() >= poll_end:
                    break
                try:
                    payload = response.json()
                except ValueError:
                    payload = {}
                if response.status_code == step.get("expected_status") and all(
                    self._get_by_path(payload, path) is not None for path in step.get("save_as", {}).values()
                ):
                    break
                time.sleep(5)

            response_text = getattr(response, "text", "")
            logger.info(f"Live-stream step {method} {url} -> {response.status_code}")

            expected_status = step.get("expected_status")
            if expected_status is not None:
                assert response.status_code == expected_status, (
                    f"Step {method} {url} expected status {expected_status}, got "
                    f"{response.status_code}: {response_text}"
                )
            for substr in _as_list(self._substitute(step.get("expected_contains"), context)):
                assert substr in response_text, (
                    f"Step {method} {url}: expected response to contain {substr!r}, got: {response_text}"
                )
            contains_any = _as_list(self._substitute(step.get("expected_contains_any"), context))
            if contains_any:
                assert any(substr in response_text for substr in contains_any), (
                    f"Step {method} {url}: expected response to contain any of {contains_any!r}, got: {response_text}"
                )
            for substr in _as_list(self._substitute(step.get("expected_not_contains"), context)):
                assert substr not in response_text, (
                    f"Step {method} {url}: expected response to NOT contain {substr!r}, got: {response_text}"
                )

            save_as = step.get("save_as")
            if save_as:
                try:
                    response_json = response.json()
                except ValueError:
                    response_json = {}
                for ctx_key, field_path in save_as.items():
                    context[ctx_key] = self._get_by_path(response_json, field_path)

            if step.get("wait_sec"):
                time.sleep(step["wait_sec"])
            elif method == "POST" and resource == "STREAMS" and response.status_code == 202:
                self._wait_streams_running(execution_setup, response)

            responses.append(response)
        return responses, context
