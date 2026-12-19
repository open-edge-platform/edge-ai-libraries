# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""HTTP route allowlist and ASGI delivery boundaries for operation metrics."""

import asyncio
from contextvars import ContextVar
from time import perf_counter

from starlette.requests import ClientDisconnect

from utils.service_metrics import Operation, measure_stage

HTTP_ROUTES = {
    ("POST", "/v1/audio/transcriptions"): ("upload", "unresolved"),
    ("POST", "/v1/audio/transcriptions/stream"): ("upload", "ndjson"),
    ("POST", "/transcriptions"): ("vss_transcription", "unresolved"),
    ("POST", "/api/v1/transcriptions"): ("vss_transcription", "unresolved"),
}
_current = ContextVar("audio_analyzer_http_operation", default=None)


def select_mode(mode):
    if (state := _current.get()) is not None:
        state.operation.set_mode(mode)


def accept_upload():
    if (state := _current.get()) is not None:
        state.accepted = perf_counter()
        return state.operation.labels
    return None


def mark_stream_frame(*, text=False, completed=False):
    if (state := _current.get()) is not None:
        state.frame_text = text
        state.frame_completed = completed


def http_stage(stage):
    state = _current.get()
    return measure_stage(state.operation.labels if state is not None else None, stage)


def fail_operation():
    if (state := _current.get()) is not None:
        state.failed = True


class HttpOperation:
    def __init__(self, operation):
        self.operation = operation
        self.accepted = None
        self.first_text_sent = False
        self.completed_sent = False
        self.frame_text = False
        self.frame_completed = False
        self.failed = False


class OperationMetricsMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        route = None
        if scope["type"] == "http":
            path = scope["path"]
            root = scope.get("root_path", "")
            if root and path.startswith(root + "/"):
                path = path[len(root):]
            route = HTTP_ROUTES.get((scope["method"], path))
        if route is None:
            await self.app(scope, receive, send)
            return

        operation = Operation(*route)
        state = HttpOperation(operation)
        token = _current.set(state)
        status = None
        disconnected = False

        async def receive_with_metrics():
            nonlocal disconnected
            message = await receive()
            if message["type"] == "http.disconnect":
                disconnected = True
            return message

        async def send_with_metrics(message):
            nonlocal status, disconnected
            try:
                await send(message)
            except OSError:
                disconnected = True
                raise
            if disconnected:
                return
            if message["type"] == "http.response.start":
                status = message["status"]
            elif message["type"] == "http.response.body":
                if state.frame_text and not state.first_text_sent and state.accepted is not None:
                    state.first_text_sent = True
                    operation.first_text(state.accepted)
                state.completed_sent |= state.frame_completed
                state.frame_completed = state.frame_text = False
                if not message.get("more_body", False):
                    if state.failed or status is None or status >= 500:
                        operation.finish("error", "response")
                    elif status >= 400:
                        operation.finish("rejected", "response")
                    elif operation.labels["mode"] in ("sse", "ndjson") and not state.completed_sent:
                        operation.finish("error", "incomplete_stream")
                    else:
                        operation.finish("ok", "response")

        try:
            await self.app(scope, receive_with_metrics, send_with_metrics)
        except (ClientDisconnect, asyncio.CancelledError):
            disconnected = True
            raise
        finally:
            try:
                if disconnected:
                    operation.finish("cancelled", "disconnect")
                else:
                    operation.finish("error", "incomplete_response")
            finally:
                _current.reset(token)
