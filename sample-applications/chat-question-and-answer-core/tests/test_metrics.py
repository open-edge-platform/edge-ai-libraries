# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import asyncio
import json
import sys
import threading
import time
import types
from typing import Optional

import httpx
import pytest
from langchain_core.language_models.llms import LLM
from langchain_core.outputs import GenerationChunk
from langchain_core.prompts import ChatPromptTemplate
from prometheus_client import REGISTRY

from tests.test_sources import (
    FakeAnswerChain, FakePipeline, FakePipelineLLM, FakeReranker, FakeStreamer, FakeVectorStore, CANDIDATES,
)

REQUEST = {
    "ok": ("requests_total", {"outcome": "ok"}),
    "error": ("requests_total", {"outcome": "error"}),
    "request": ("request_seconds_count", {}),
    "ttft": ("ttft_seconds_count", {}),
    "decode": ("decode_tokens_per_second_count", {}),
    "output_tokens": ("output_tokens_total", {}),
    "in_flight": ("requests_in_flight", {}),
    "queue": ("queue_wait_seconds_count", {}),
}


def measure(name, **labels):
    return REGISTRY.get_sample_value(f"chatqna_{name}", labels) or 0


class Snapshot:
    """Deltas of the /chat request series."""

    def __init__(self):
        self.before = self.read()

    @staticmethod
    def read():
        from app.metrics import LABEL_VALUES, flush

        flush()  # Default-path recordings run on the metrics thread.
        return {key: measure(name, **LABEL_VALUES, **extra) for key, (name, extra) in REQUEST.items()}

    def changed(self):
        after = self.read()
        return {key: after[key] - self.before[key] for key in after if after[key] != self.before[key]}


def chat_labels(config, mode, sources="off"):
    return dict(operation="chat", runtime=config.MODEL_RUNTIME, mode=mode, sources=sources)


def native_labels(config, mode, sources, purpose="answer", device=None):
    return dict(runtime=config.MODEL_RUNTIME, mode=mode, sources=sources, model=config.LLM_MODEL_ID,
                device=device or config.LLM_DEVICE, purpose=purpose)


class StreamLLM(LLM):
    """Streams like HuggingFacePipeline._stream: one on_llm_new_token per generation step."""

    tokens: list = ["a ", "b"]
    delay: float = 0.0
    fail_at: Optional[int] = None

    @property
    def _llm_type(self) -> str:
        return "step"

    def _call(self, prompt, stop=None, run_manager=None, **kwargs):
        return "".join(self.tokens)

    def _stream(self, prompt, stop=None, run_manager=None, **kwargs):
        for i, text in enumerate(self.tokens):
            if self.fail_at == i:
                raise RuntimeError("generation failed")
            time.sleep(self.delay)
            if run_manager:
                run_manager.on_llm_new_token(text)
            yield GenerationChunk(text=text)


@pytest.fixture
def chain():
    from app import chain as chain_module
    return chain_module


@pytest.fixture
def config():
    from app.config import config as settings
    return settings


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from app.server import app

    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def chat(mocker, chain, config):
    """Default /chat path (RETURN_SOURCES off, no documents); call it with the LLM to use."""

    mocker.patch.object(config, "RETURN_SOURCES", False)
    mocker.patch.object(config, "RETRIEVAL_TRANSLATE_PROMPT", "")
    mocker.patch.object(chain, "vectorstore", None)
    mocker.patch.object(chain, "prompt", ChatPromptTemplate.from_template("{context}Q: {question}"), create=True)
    mocker.patch("app.server.get_retriever", return_value=None)
    return lambda llm: mocker.patch.object(chain, "llm", llm, create=True)


def test_metrics_scrape_keeps_request_series_and_lists_new_families(client):
    from prometheus_client.parser import text_string_to_metric_families
    from app.metrics import LABEL_VALUES

    response = client.get("/metrics")

    assert response.status_code == 200
    families = list(text_string_to_metric_families(response.text))
    request = {(sample.name, sample.labels.get("outcome")) for family in families for sample in family.samples
              if all(sample.labels.get(key) == value for key, value in LABEL_VALUES.items())}
    # Series Handheld consumes; renaming or relabelling any of them breaks its dashboards.
    for sample in ("ttft_seconds_bucket", "decode_tokens_per_second_bucket", "input_tokens_total",
                   "output_tokens_total", "requests_in_flight", "queue_wait_seconds_bucket", "request_seconds_bucket"):
        assert (f"chatqna_{sample}", None) in request
    for outcome in ("ok", "error", "timeout"):
        assert ("chatqna_requests_total", outcome) in request
    types = {family.name: family.type for family in families}
    for family, kind in (
        ("operation_seconds", "histogram"), ("first_stream_text_seconds", "histogram"), ("stage_seconds", "histogram"),
        ("indexed_items", "counter"), ("generation_attempt_seconds", "histogram"), ("native_tokens", "counter"),
        ("native_ttft_seconds", "histogram"), ("native_decode_tokens_per_second", "histogram"),
        ("ollama_evaluation_seconds", "histogram"), ("ollama_evaluation_tokens_per_second", "histogram"),
    ):
        assert types.get(f"chatqna_{family}") == kind


def test_metrics_scrape_failure_returns_503_and_logs_cause(client, mocker, caplog):
    mocker.patch("app.server.generate_latest", side_effect=RuntimeError("collector broken"))

    response = client.get("/metrics")

    assert response.status_code == 503
    assert "collector broken" in caplog.text


@pytest.mark.parametrize("sources", [False, True], ids=["sources-off", "sources-on"])
@pytest.mark.parametrize("stream", [False, True], ids=["buffered", "stream"])
def test_chat_records_each_request_once(client, mocker, chain, config, chat, stream, sources):
    chat(StreamLLM())
    if sources:
        pytest.importorskip("transformers")
        mocker.patch("transformers.TextIteratorStreamer", FakeStreamer)
        mocker.patch.object(config, "RETURN_SOURCES", True)
        mocker.patch.object(config, "_ENABLE_RERANK", True)
        mocker.patch.object(chain, "vectorstore", FakeVectorStore(CANDIDATES))
        mocker.patch.object(chain, "reranker", FakeReranker(), create=True)
        # Streams go through the HF pipeline of the OpenVINO LLM; buffered answers through the chain.
        mocker.patch.object(chain, "llm", FakePipelineLLM(FakePipeline(tokens=["a ", "b"])), create=True)
        mocker.patch.object(chain, "build_answer_chain", return_value=FakeAnswerChain(["a ", "b"]))
    labels = chat_labels(config, "stream" if stream else "buffered", "on" if sources else "off")
    before = {name: measure(name, **labels, **extra) for name, extra in (
        ("operation_seconds_count", {"outcome": "ok"}), ("first_stream_text_seconds_count", {}))}
    snap = Snapshot()

    response = client.post("/chat", json={"input": "Q?", "stream": stream})

    assert response.status_code == 200
    changed = snap.changed()
    # Queue wait is streamed-only: here the generation lock of a RETURN_SOURCES stream.
    assert {key: changed.get(key, 0) for key in ("ok", "error", "request", "ttft", "in_flight", "queue")} == {
        "ok": 1, "error": 0, "request": 1, "ttft": int(stream), "in_flight": 0, "queue": int(stream and sources)}
    assert measure("operation_seconds_count", **labels, outcome="ok") == before["operation_seconds_count"] + 1
    assert measure("first_stream_text_seconds_count", **labels) == before["first_stream_text_seconds_count"] + stream


def test_failure_after_200_is_error_and_frames_without_text_are_not_first_text(client, mocker, chat, config):
    async def frames(_):
        yield 'event: sources\ndata: {"sources": []}\n\n'
        yield "data: \n\n"
        yield "data:  \ndata: \t\n\n"
        raise RuntimeError("failed before answer text")

    chat(StreamLLM())
    mocker.patch.object(config, "RETURN_SOURCES", True)
    mocker.patch("app.server.process_query_with_sources", frames)
    labels = chat_labels(config, "stream", "on")
    first = measure("first_stream_text_seconds_count", **labels)
    errors = measure("operation_seconds_count", **labels, outcome="error")
    snap = Snapshot()

    assert client.post("/chat", json={"input": "Q?", "stream": True}).status_code == 200
    assert snap.changed() == {"error": 1}
    assert measure("operation_seconds_count", **labels, outcome="error") == errors + 1
    assert measure("first_stream_text_seconds_count", **labels) == first


def test_caller_rejection_is_rejected_not_error(client, chat, config):
    labels = chat_labels(config, "buffered")
    before = measure("operation_seconds_count", **labels, outcome="rejected")
    snap = Snapshot()

    assert client.post("/chat", json={"input": "", "stream": False}).status_code == 422
    assert snap.changed() == {}
    assert measure("operation_seconds_count", **labels, outcome="rejected") == before + 1


async def test_client_disconnect_is_not_counted_and_restores_in_flight(chat, config):
    from app.server import app

    chat(StreamLLM(tokens=["t "] * 200, delay=0.005))
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
        "path": "/chat", "raw_path": b"/chat", "root_path": "", "query_string": b"",
        "headers": [(b"content-type", b"application/json")], "client": ("test", 1), "server": ("test", 80),
    }
    body = json.dumps({"input": "Q?", "stream": True}).encode()
    gone = asyncio.Event()
    in_flight = []
    labels = chat_labels(config, "stream")
    before = measure("operation_seconds_count", **labels, outcome="disconnected")
    snap = Snapshot()

    request = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive():
        if request:
            return request.pop()
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.body" and message.get("body") and not gone.is_set():
            in_flight.append(Snapshot.read()["in_flight"] - snap.before["in_flight"])
            gone.set()

    await asyncio.wait_for(app(scope, receive, send), timeout=10)

    assert in_flight == [1]
    assert snap.changed() == {}
    assert measure("operation_seconds_count", **labels, outcome="disconnected") == before + 1


async def test_buffered_chat_waits_for_generation_lock_off_the_event_loop(chain, chat):
    from app.server import app

    chat(StreamLLM())
    assert chain._generation_lock.acquire(timeout=5)
    # If the handler blocked the event loop on the lock, this release lets the test fail instead of hang.
    fallback = threading.Timer(3, chain._generation_lock.release)
    fallback.start()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        answer = asyncio.create_task(http.post("/chat", json={"input": "Q?", "stream": False}))
        await asyncio.sleep(0.2)
        assert (await http.get("/health")).status_code == 200
        assert not answer.done()
        fallback.cancel()
        chain._generation_lock.release()
        response = await asyncio.wait_for(answer, timeout=5)

    assert response.json() == {"status": "Success", "metadata": "a b"}


def test_metrics_failures_never_break_chat(client, mocker, chat):
    from app import metrics, service_metrics

    chat(StreamLLM())
    for metric in (metrics.REQUESTS_TOTAL, metrics.REQUESTS_IN_FLIGHT, metrics.REQUEST_SECONDS, metrics.TTFT_SECONDS,
                   service_metrics.OPERATION_SECONDS, service_metrics.FIRST_TEXT):
        mocker.patch.object(metric, "labels", side_effect=RuntimeError("recording failed"))

    assert client.post("/chat", json={"input": "Q?", "stream": True}).text == "data: a \n\ndata: b\n\n"
    assert client.post("/chat", json={"input": "Q?", "stream": False}).json()["metadata"] == "a b"


class PerfMetrics:
    """OpenVINO GenAI perf metrics: TTFT 0.5 ms, 7 input and 5 output tokens 100 ms apart."""

    raw_metrics = types.SimpleNamespace(m_new_token_times=[1_000.0, 1_100.0, 1_200.0, 1_300.0, 1_400.0])

    def get_ttft(self):
        return types.SimpleNamespace(mean=0.5)

    def get_num_generated_tokens(self):
        return 5

    def get_num_input_tokens(self):
        return 7


@pytest.mark.parametrize("stream", [False, True], ids=["buffered", "stream"])
def test_genai_records_native_stats_and_splits_retrieval_rewrite(client, monkeypatch, mocker, chat, config, stream):
    pytest.importorskip("torch")
    from tests.test_xpu import FakeOVPipe, FakeStreamingStatus
    from app.openvino_xpu import GenAILLM

    class PerfPipe(FakeOVPipe):
        def generate(self, prompt, generation_config, streamer):
            super().generate(prompt, generation_config, streamer)
            return types.SimpleNamespace(perf_metrics=PerfMetrics())

    monkeypatch.setitem(sys.modules, "openvino_genai", types.SimpleNamespace(StreamingStatus=FakeStreamingStatus))
    chat(GenAILLM(ov_pipe=PerfPipe(chunks=["a ", "b ", "c ", "d ", "e"]), max_new_tokens=100))
    mocker.patch.object(config, "RETURN_SOURCES", True)
    mocker.patch.object(config, "RETRIEVAL_TRANSLATE_PROMPT", "Rewrite {question}")
    answer = native_labels(config, "stream" if stream else "buffered", "on")
    rewrite = {**answer, "purpose": "retrieval_rewrite"}
    fields = {
        "ttft": lambda: measure("native_ttft_seconds_sum", **answer),
        "decode": lambda: measure("native_decode_tokens_per_second_sum", **answer),
        "input": lambda: measure("native_tokens_total", **answer, direction="input"),
        "output": lambda: measure("native_tokens_total", **answer, direction="output"),
        "rewrite_output": lambda: measure("native_tokens_total", **rewrite, direction="output"),
        "rewrite_ttft": lambda: measure("native_ttft_seconds_count", **rewrite),
    }
    before = {key: read() for key, read in fields.items()}
    snap = Snapshot()

    assert client.post("/chat", json={"input": "Q?", "stream": stream}).status_code == 200

    assert {key: read() - before[key] for key, read in fields.items()} == pytest.approx(
        {"ttft": 0.0005, "decode": 10, "input": 7, "output": 5, "rewrite_output": 5, "rewrite_ttft": 1})
    request = snap.changed()
    # The request series only cover streamed answers.
    assert {key: request.get(key, 0) for key in ("ttft", "decode", "output_tokens")} == (
        {"ttft": 1, "decode": 1, "output_tokens": 5} if stream else {"ttft": 0, "decode": 0, "output_tokens": 0})


def test_ollama_records_terminal_evaluation_not_decode(client, mocker, chat, config):
    OllamaLLM = pytest.importorskip("langchain_ollama").OllamaLLM
    llm = OllamaLLM(model="test-model")
    chat(llm)
    mocker.patch.object(config, "MODEL_RUNTIME", "ollama")
    responses = (
        {"response": "a", "done": False, "eval_count": 999},
        {"response": "", "done": True, "prompt_eval_count": 11, "eval_count": 4, "eval_duration": 200_000_000},
    )

    async def generate(**_):
        async def chunks():
            for response in responses:
                yield response
        return chunks()

    mocker.patch.object(llm._async_client, "generate", side_effect=generate)
    labels = native_labels(config, "stream", "off", device="unknown")
    fields = {
        "input": lambda: measure("native_tokens_total", **labels, direction="input"),
        "output": lambda: measure("native_tokens_total", **labels, direction="output"),
        "duration": lambda: measure("ollama_evaluation_seconds_sum", **labels),
        "rate": lambda: measure("ollama_evaluation_tokens_per_second_sum", **labels),
        "ttft": lambda: measure("native_ttft_seconds_count", **labels),
        "decode": lambda: measure("native_decode_tokens_per_second_count", **labels),
    }
    before = {key: read() for key, read in fields.items()}

    assert client.post("/chat", json={"input": "Q?", "stream": True}).status_code == 200
    assert {key: read() - before[key] for key, read in fields.items()} == pytest.approx(
        {"input": 11, "output": 4, "duration": .2, "rate": 20, "ttft": 0, "decode": 0})
