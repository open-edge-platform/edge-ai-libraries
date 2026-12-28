import asyncio
import io
import json
import tarfile
import zipfile

import httpx
import pytest

from src.plugins.geti_plugin import GetiPlugin


def model_archive() -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("models/vehicle.xml", "xml")
        archive.writestr("models/vehicle.bin", "bin")
    return stream.getvalue()


@pytest.fixture
def rest_client(monkeypatch):
    requests = []
    models = [{
        "id": "model-1", "name": "Vehicle Detector", "task": "detection",
        "architecture": "YOLOX", "training_info": {"status": "successful", "device": {"type": "cuda", "name": "GPU"}},
        "variants": [
            {"id": "variant-fp16", "format": "openvino", "precision": "fp16", "weights_size": 1024,
             "optimal_confidence_threshold": 0.65,
             "evaluations": [{"subset": "testing", "metrics": [
                 {"name": "mAP", "value": 0.5, "primary": False},
                 {"name": "mAP@0.5", "value": 0.8, "primary": True},
             ]}]},
            {"id": "variant-int8", "format": "openvino", "precision": "int8"},
        ],
    }, {
        "id": "model-2", "name": "Failed Detector", "training_info": {"status": "failed"},
        "variants": [],
    }, {
        "id": "model-3", "name": "Training Detector", "training_info": {"status": "in_progress"},
        "variants": [{"id": "pending", "format": "openvino", "precision": "fp16"}],
    }, {
        "id": "model-4", "name": "Unknown Detector", "variants": [],
    }]

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert "Authorization" not in request.headers
        if request.url.path == "/api/projects":
            return httpx.Response(200, json=[{"id": "project-1", "name": "Vision",
                                              "task": {"task_type": "detection", "labels": [{"id": "l1", "name": "car"}]}}])
        if request.url.path == "/api/projects/project-1/models":
            return httpx.Response(200, json=models)
        for model in models:
            if request.url.path == f"/api/projects/project-1/models/{model['id']}":
                return httpx.Response(200, json=model)
        if request.url.path.endswith("/variants/variant-fp16/binary"):
            return httpx.Response(200, content=model_archive())
        return httpx.Response(404)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://geti.test/api")

    async def get_client(self, session):
        session.http_client = client
        return client

    monkeypatch.setattr(GetiPlugin, "_get_http_client", get_client)
    return requests


@pytest.mark.asyncio
async def test_list_models_uses_project_model_api(rest_client):
    plugin = GetiPlugin()
    session = plugin._build_session({"GETI_HOST": "https://geti.test"})
    result = await plugin._list_models_async(session, {"precision": "FP16"})

    assert result["total"] == 2
    assert result["items"][0]["name"] == "Vehicle Detector"
    assert result["items"][0]["model_type"] == "detection"
    assert result["items"][0]["metadata"]["training_status"] == "successful"
    assert result["items"][0]["metadata"]["variants"][0]["variant_id"] == "variant-fp16"
    assert [str(request.url) for request in rest_client] == [
        "https://geti.test/api/projects",
        "https://geti.test/api/projects/project-1/models",
    ]


@pytest.mark.asyncio
async def test_list_models_applies_architecture_and_variant_filters(rest_client):
    plugin = GetiPlugin()
    session = plugin._build_session({"GETI_HOST": "https://geti.test"})

    result = await plugin._list_models_async(session, {
        "architecture": "yolox",
        "variant_id": "variant-int8",
        "precision": "INT8",
    })

    assert result["total"] == 1
    assert result["items"][0]["metadata"]["variants"][0]["variant_id"] == "variant-int8"


@pytest.mark.asyncio
async def test_list_models_includes_variant_and_model_metadata(rest_client):
    plugin = GetiPlugin()
    session = plugin._build_session({"GETI_HOST": "https://geti.test"})
    result = await plugin._list_models_async(session, {"model_name": "vehicle"})

    metadata = result["items"][0]["metadata"]
    assert metadata["task_labels"] == ["car"]
    assert metadata["training_device"] == "cuda"
    fp16, int8 = metadata["variants"]
    assert fp16["weights_size"] == 1024
    assert fp16["optimal_confidence_threshold"] == 0.65
    assert fp16["metrics"] == {"mAP": 0.5, "mAP@0.5": 0.8}
    assert fp16["primary_metric"] == {"name": "mAP@0.5", "value": 0.8}
    assert int8["metrics"] == {} and int8["primary_metric"] is None


@pytest.mark.asyncio
async def test_list_models_includes_training_status_and_models_without_variants(rest_client):
    plugin = GetiPlugin()
    session = plugin._build_session({"GETI_HOST": "https://geti.test"})
    result = await plugin._list_models_async(session)

    statuses = {item["name"]: item["metadata"]["training_status"] for item in result["items"]}
    assert statuses == {
        "Vehicle Detector": "successful", "Failed Detector": "failed",
        "Training Detector": "in_progress", "Unknown Detector": None,
    }
    assert result["items"][1]["metadata"]["variants"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("requested_training_status,model_id,model_training_status", [
    ("SUCCESSFUL", "model-1", "successful"),
    ("failed", "model-2", "failed"),
    ("in_progress", "model-3", "in_progress"),
])
async def test_list_models_filters_training_status_before_pagination(
    rest_client, requested_training_status, model_id, model_training_status,
):
    plugin = GetiPlugin()
    session = plugin._build_session({"GETI_HOST": "https://geti.test"})

    result = await plugin._list_models_async(session, {"training_status": requested_training_status}, limit=1)

    assert result["total"] == 1
    assert [item["metadata"]["model_id"] for item in result["items"]] == [model_id]
    assert result["items"][0]["metadata"]["training_status"] == model_training_status


@pytest.mark.asyncio
@pytest.mark.parametrize("requested_training_status", ["", ["successful"]])
async def test_list_models_rejects_invalid_training_status_filter(rest_client, requested_training_status):
    plugin = GetiPlugin()
    session = plugin._build_session({"GETI_HOST": "https://geti.test"})

    with pytest.raises(ValueError, match="training_status must be a non-empty string"):
        await plugin._list_models_async(session, {"training_status": requested_training_status})

    assert not rest_client


@pytest.fixture
def filter_catalog(monkeypatch):
    def variant(variant_id, fmt, precision, size, threshold, primary):
        metrics = [] if primary is None else [{"name": "mAP@0.5", "value": primary, "primary": True}]
        return {"id": variant_id, "format": fmt, "precision": precision, "weights_size": size,
                "optimal_confidence_threshold": threshold,
                "evaluations": [{"subset": "testing", "metrics": metrics}]}

    models = [
        {"id": "cpu-model", "name": "Cpu Model",
         "training_info": {"status": "successful", "device": {"type": "cpu", "name": "CPU"}},
         "variants": [variant("cpu-ov", "openvino", "fp16", 1000, 0.5, 0.6),
                      variant("cpu-zero", "openvino", "int8", 0, None, None)]},
        {"id": "gpu-model", "name": "Gpu Model",
         "training_info": {"status": "successful", "device": {"type": "cuda", "name": "Tesla V100"}},
         "variants": [variant("gpu-pt", "pytorch", "fp32", 5000, None, 0.9),
                      variant("gpu-ov", "openvino", "fp16", 2000, 0.5750000000000001, 0.9)]},
        {"id": "old-model", "name": "Old Model",
         "training_info": {"status": "successful", "device": None},
         "variants": [variant("old-ov", "openvino", "fp16", 3000, 0.8, None)]},
    ]

    async def get_projects(self, session, project_id=None):
        return [{"id": "project-1", "name": "Vision", "project": {"task": {"task_type": "detection"}}}]

    async def get_models(self, session, project_id):
        return models

    monkeypatch.setattr(GetiPlugin, "get_projects", get_projects)
    monkeypatch.setattr(GetiPlugin, "_get_project_models", get_models)
    plugin = GetiPlugin()
    return plugin, plugin._build_session({"GETI_HOST": "https://geti.test"})


def listed_variants(result):
    return {item["metadata"]["model_id"]: [v["variant_id"] for v in item["metadata"]["variants"]]
            for item in result["items"]}


@pytest.mark.asyncio
@pytest.mark.parametrize("requested,expected", [("CUDA", ["gpu-model"]), ("cpu", ["cpu-model"]), ("xpu", [])])
async def test_list_models_filters_training_device(filter_catalog, requested, expected):
    plugin, session = filter_catalog

    result = await plugin._list_models_async(session, {"training_device": requested})

    assert [item["metadata"]["model_id"] for item in result["items"]] == expected


@pytest.mark.asyncio
async def test_list_models_filters_variants_by_weights_size_range(filter_catalog):
    plugin, session = filter_catalog

    result = await plugin._list_models_async(session, {"weights_size": {"min": 1500, "max": 3000}})

    assert listed_variants(result) == {"gpu-model": ["gpu-ov"], "old-model": ["old-ov"]}


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [5000, 5000.0])
async def test_list_models_filters_exact_weights_size(filter_catalog, size):
    plugin, session = filter_catalog

    result = await plugin._list_models_async(session, {"weights_size": size})

    assert listed_variants(result) == {"gpu-model": ["gpu-pt"]}

@pytest.mark.asyncio
@pytest.mark.parametrize("size", [2000, 2000.0, 2e3])
async def test_list_models_accepts_whole_number_float_weights_size(filter_catalog, size):
    plugin, session = filter_catalog

    result = await plugin._list_models_async(session, {"weights_size": size})

    assert listed_variants(result) == {"gpu-model": ["gpu-ov"]}

@pytest.mark.asyncio
async def test_list_models_filters_zero_weights_size(filter_catalog):
    plugin, session = filter_catalog

    result = await plugin._list_models_async(session, {"weights_size": 0})

    assert listed_variants(result) == {"cpu-model": ["cpu-zero"]}


@pytest.mark.asyncio
async def test_list_models_filters_threshold_with_float_tolerance_and_skips_null(filter_catalog):
    plugin, session = filter_catalog

    result = await plugin._list_models_async(session, {"optimal_confidence_threshold": 0.575})

    assert listed_variants(result) == {"gpu-model": ["gpu-ov"]}


@pytest.mark.asyncio
@pytest.mark.parametrize("primary_filter,expected", [
    ({"min": 0.8}, {"gpu-model": ["gpu-pt", "gpu-ov"]}),
    ({"max": 0.7}, {"cpu-model": ["cpu-ov"]}),
    (0.9, {"gpu-model": ["gpu-pt", "gpu-ov"]}),
])
async def test_list_models_filters_primary_metric_value(filter_catalog, primary_filter, expected):
    plugin, session = filter_catalog

    result = await plugin._list_models_async(session, {"primary_metric": primary_filter})

    assert listed_variants(result) == expected


@pytest.mark.asyncio
async def test_list_models_combines_numeric_filters(filter_catalog):
    plugin, session = filter_catalog

    result = await plugin._list_models_async(session, {
        "training_device": "cuda", "weights_size": {"max": 3000}, "primary_metric": {"min": 0.8},
    })

    assert listed_variants(result) == {"gpu-model": ["gpu-ov"]}


@pytest.mark.asyncio
@pytest.mark.parametrize("filter_name,value,message", [
    ("training_device", "gpu", "Use 'xpu' for Intel GPUs or 'cuda' for NVIDIA GPUs"),
    ("training_device", ["cpu"], "training_device must be one of"),
    ("weights_size", -5, "weights_size must be an integer greater than or equal to 0"),
    ("weights_size", 1500.5, "weights_size must be an integer greater than or equal to 0"),
    ("weights_size", True, "weights_size must be an integer greater than or equal to 0"),
    ("weights_size", float("inf"), "weights_size must be an integer greater than or equal to 0"),
    ("weights_size", "10", "weights_size must be an integer greater than or equal to 0"),
    ("weights_size", {"min": 5, "max": 1}, "'min' must not be greater than 'max'"),
    ("weights_size", 10**400, "weights_size must be an integer greater than or equal to 0"),
    ("weights_size", {}, "needs 'min' and/or 'max'"),
    ("optimal_confidence_threshold", 1.5, "between 0 and 1"),
    ("optimal_confidence_threshold", {"min": -0.1}, "between 0 and 1"),
    ("primary_metric", {"name": "mAP@0.5", "min": 0.7}, "accepts only 'min' and 'max'"),
    ("primary_metric", float("nan"), "primary_metric must be a number between 0 and 1"),
])
async def test_list_models_rejects_invalid_new_filters(filter_catalog, filter_name, value, message):
    plugin, session = filter_catalog

    with pytest.raises(ValueError, match=message):
        await plugin._list_models_async(session, {filter_name: value})


@pytest.mark.asyncio
@pytest.mark.parametrize("name,model_id,error", [
    ("Failed Detector", "model-2", "failed during training"),
    ("Training Detector", "model-3", "training is still in progress"),
    ("Unknown Detector", "model-4", "did not provide a valid training status"),
])
@pytest.mark.parametrize("use_ids", [False, True])
async def test_download_rejects_unsuccessful_training(rest_client, tmp_path, name, model_id, error, use_ids):
    config = {"project_id": "project-1", "model_id": model_id} if use_ids else {}
    result = await GetiPlugin().download(
        name, str(tmp_path), resolved_config={"GETI_HOST": "https://geti.test"}, config=config,
    )

    assert result["success"] is False
    assert error in result["error"]
    assert not any("/binary" in str(request.url) for request in rest_client)


@pytest.mark.asyncio
async def test_download_rechecks_status_after_model_discovery(rest_client, monkeypatch, tmp_path):
    async def stale_models(self, session, project_id):
        return [{
            "id": "model-2", "name": "Failed Detector", "training_info": {"status": "successful"},
            "variants": [{"id": "variant-fp16", "format": "openvino", "precision": "fp16"}],
        }]

    monkeypatch.setattr(GetiPlugin, "_get_project_models", stale_models)
    result = await GetiPlugin().download(
        "Failed Detector", str(tmp_path), resolved_config={"GETI_HOST": "https://geti.test"},
    )

    assert result["success"] is False
    assert "failed during training" in result["error"]
    assert not any("/binary" in str(request.url) for request in rest_client)


@pytest.mark.asyncio
@pytest.mark.parametrize("failed_first", [True, False])
async def test_search_prioritizes_missing_variant_over_failed_training(monkeypatch, failed_first):
    async def get_projects(self, session):
        project_ids = ["failed", "successful"] if failed_first else ["successful", "failed"]
        return [{"id": project_id} for project_id in project_ids]

    async def get_models(self, session, project_id):
        status = "failed" if project_id == "failed" else "successful"
        return [{"id": project_id, "name": "Detector", "training_info": {"status": status}, "variants": []}]

    monkeypatch.setattr(GetiPlugin, "get_projects", get_projects)
    monkeypatch.setattr(GetiPlugin, "_get_project_models", get_models)
    plugin = GetiPlugin()
    session = plugin._build_session({"GETI_HOST": "https://geti.test"})

    model_id, project_id, variant_id, error, ignored = await plugin.search_model(
        session, "Detector", precision="fp16", model_format="openvino",
    )
    assert (model_id, project_id, variant_id, ignored) == (None, None, None, None)
    assert error == "No model variant matched the requested criteria."


@pytest.mark.asyncio
async def test_search_continues_after_failed_model_to_find_usable_match(monkeypatch):
    async def get_projects(self, session):
        return [{"id": "failed"}, {"id": "successful"}]

    async def get_models(self, session, project_id):
        if project_id == "failed":
            return [{"id": "failed-model", "name": "Detector", "training_info": {"status": "failed"}}]
        return [{
            "id": "successful-model", "name": "Detector", "training_info": {"status": "successful"},
            "variants": [{"id": "variant-fp16", "format": "openvino", "precision": "fp16"}],
        }]

    monkeypatch.setattr(GetiPlugin, "get_projects", get_projects)
    monkeypatch.setattr(GetiPlugin, "_get_project_models", get_models)
    plugin = GetiPlugin()
    session = plugin._build_session({"GETI_HOST": "https://geti.test"})

    result = await plugin.search_model(session, "Detector", precision="fp16", model_format="openvino")
    assert result == ("successful-model", "successful", "variant-fp16", None, [])


@pytest.mark.asyncio
async def test_download_reports_model_not_found(rest_client, tmp_path):
    result = await GetiPlugin().download(
        "Missing Detector", str(tmp_path), resolved_config={"GETI_HOST": "https://geti.test"},
    )

    assert result["success"] is False
    assert result["error"] == "Model not found: Missing Detector"
    assert not any("/binary" in str(request.url) for request in rest_client)


@pytest.mark.asyncio
async def test_download_uses_model_variant_binary_and_extracts(rest_client, tmp_path):
    plugin = GetiPlugin()
    session = plugin._build_session({"GETI_HOST": "https://geti.test"})
    download_dir = []
    path, error, ignored = await plugin.download_model_from_geti(
        session, "model-1", str(tmp_path), "Vehicle Detector",
        project_id="project-1", precision="FP16", model_format="OpenVINO",
        _model_download_dir=download_dir,
    )

    assert error is None
    assert ignored == []
    assert path == str(tmp_path / "geti" / "vehicle detector" / "fp16")
    assert (tmp_path / "geti" / "vehicle detector" / "fp16" / "vehicle.xml").read_text() == "xml"
    assert download_dir == [path]
    assert str(rest_client[-1].url) == (
        "https://geti.test/api/projects/project-1/models/model-1/variants/variant-fp16/binary"
    )


@pytest.mark.asyncio
async def test_download_unwraps_enum_precision_from_config(rest_client, tmp_path):
    """Regression test: the API's shared ``Config`` model types ``precision`` as
    the ``ModelPrecision`` (str, Enum), not a plain string. ``str(enum_member)``
    yields ``"ModelPrecision.FP16"`` rather than ``"fp16"`` on this project's
    Python version, so passing the enum straight through to variant filtering
    previously caused every variant match to fail with "Model not found",
    even though the *same* request without ``config`` succeeded.
    """
    from src.api.models import ModelPrecision

    plugin = GetiPlugin()
    result = await plugin.download(
        "Vehicle Detector", str(tmp_path),
        resolved_config={"GETI_HOST": "https://geti.test"},
        config={"model_format": "openvino", "precision": ModelPrecision.FP16},
    )

    assert result["success"] is True


@pytest.mark.asyncio
async def test_list_models_sync_entrypoint_survives_repeated_thread_offload():
    """Regression test: the API layer calls the sync `list_models()` via
    `asyncio.to_thread(...)` on every request. Each call previously used two
    separate `asyncio.run()` invocations (one for the listing, one to close
    the session), which opened and closed two different event loops. httpx's
    real (socket-bound) transport is created under the first loop, so closing
    it under the second, already-different loop raised "Event loop is
    closed". `list_models()` must run the listing and the session close
    inside a single event loop.

    A real TCP server is used here (rather than `httpx.MockTransport`)
    because the mock transport bypasses the asyncio selector/transport
    machinery entirely and does not reproduce the failure.
    """
    responses = {
        "/api/projects": [{"id": "project-1", "name": "Vision"}],
        "/api/projects/project-1/models": [{
            "id": "model-1", "name": "Vehicle Detector", "task": "detection",
            "architecture": "YOLOX",
            "variants": [{"id": "variant-fp16", "format": "openvino", "precision": "fp16"}],
        }],
    }

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        request_line = await reader.readline()
        path = request_line.decode().split(" ")[1]
        while (await reader.readline()) not in (b"\r\n", b""):
            pass
        body = json.dumps(responses.get(path)).encode()
        status = "200 OK" if path in responses else "404 Not Found"
        writer.write(
            f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body
        )
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        serve_task = asyncio.create_task(server.serve_forever())
        try:
            plugin = GetiPlugin()
            resolved_config = {"GETI_HOST": f"http://127.0.0.1:{port}"}
            for _ in range(2):
                result = await asyncio.to_thread(
                    plugin.list_models, filters={}, limit=50, offset=0, resolved_config=resolved_config,
                )
                assert result["total"] == 1
        finally:
            serve_task.cancel()


def test_geti_config_requires_only_the_server_host():
    keys = {key.name: key for key in GetiPlugin().hub_config_keys()}
    assert set(keys) == {"GETI_HOST"}
    assert keys["GETI_HOST"].required is True


def test_geti_tar_extraction_rejects_symlink_traversal(tmp_path):
    archive_path = tmp_path / "malicious.tar.gz"
    extract_dir = tmp_path / "extracted"
    extract_dir.mkdir()
    payload = b"outside the extraction directory"

    with tarfile.open(archive_path, "w:gz") as archive:
        link = tarfile.TarInfo("link")
        link.type = tarfile.SYMTYPE
        link.linkname = "../outside.txt"
        archive.addfile(link)

        member = tarfile.TarInfo("link/outside.txt")
        member.size = len(payload)
        archive.addfile(member, io.BytesIO(payload))

    with pytest.raises(tarfile.FilterError):
        GetiPlugin()._safe_extract_archive(str(archive_path), str(extract_dir))

    assert not (tmp_path / "outside.txt").exists()
