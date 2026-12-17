#
# Apache v2 license
# Copyright (C) 2025 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#
import gzip
import io
import json
import sys
import tarfile
import threading
import pytest
from unittest import mock
from fastapi.testclient import TestClient
from common_utils import assert_condition

import main

client = TestClient(main.app)

@pytest.fixture(autouse=True)
def patch_config(monkeypatch, tmp_path):
    # Patch config to a test dict before each test
    if getattr(main, "config", None) is not None:
        main.config.clear()
    monkeypatch.setattr(main, "CONFIG_FILE_PATH", tmp_path / "tsam-config.json")
    main.processing_ready = True
    main.config = {
        "plugin": {"name": "plugin_name", "models": "model_name"},
        "alerts": {"opcua": {"opcua_server": "opc.tcp://localhost:4840", "node_id": "ns=2;i=2", "namespace": 2}}
    }
    yield
    if getattr(main, "config", None) is not None:
        main.config.clear()
    main.processing_ready = False


def mock_backend(monkeypatch):
    backend = mock.Mock()
    monkeypatch.setattr(main, "get_influxdb3_backend", lambda: backend)
    return backend

def test_health_check_running(monkeypatch):
    backend = mock.Mock()
    monkeypatch.setattr(main, "get_influxdb3_backend", lambda: backend)
    resp = client.get("/health")
    assert_condition(resp.status_code == 200)
    assert_condition(resp.json()["status"] == "InfluxDB 3 Core is running")

def test_health_check_not_running(monkeypatch):
    backend = mock.Mock()
    backend.check_health.side_effect = main.InfluxDB3Error("Core unavailable")
    monkeypatch.setattr(main, "get_influxdb3_backend", lambda: backend)
    resp = client.get("/health")
    assert_condition(resp.status_code == 503)
    assert_condition("InfluxDB 3 Core is not running" in resp.json()["status"])

def test_check_plugin_package_uses_plugin_root(monkeypatch, tmp_path):
    plugin_dir = tmp_path / "temperature_classifier" / "plugin"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "__init__.py").touch()
    monkeypatch.setattr(main.tempfile, "gettempdir", lambda: str(tmp_path))

    assert_condition(main.check_plugin_package(
        {"plugin": {"name": "temperature_classifier"}},
        "temperature_classifier",
    ))

@pytest.mark.parametrize("entry_name", ["plugin/__init__.py", "./plugin/__init__.py"])
def test_upload_plugin_package_accepts_temperature_plugin(monkeypatch, tmp_path, entry_name):
    plugin_content = b"def process_writes(influxdb3_local, table_batches, args=None): pass\n"
    archive_buffer = io.BytesIO()
    with tarfile.open(fileobj=archive_buffer, mode="w") as archive:
        plugin_info = tarfile.TarInfo(entry_name)
        plugin_info.size = len(plugin_content)
        archive.addfile(plugin_info, io.BytesIO(plugin_content))

    monkeypatch.setattr(main.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setenv("SAMPLE_APP", "temperature_classifier")
    response = client.post(
        "/plugin/package",
        files={"file": ("temperature_classifier.tar", archive_buffer.getvalue(), "application/x-tar")},
    )

    assert_condition(response.status_code == 200)
    assert_condition((tmp_path / "temperature_classifier" / "plugin" / "__init__.py").is_file())
def test_receive_data_success(monkeypatch):
    backend = mock.Mock()
    monkeypatch.setattr(main, "get_influxdb3_backend", lambda: backend)
    data = {
        "topic": "sensor_data",
        "tags": {"location": "factory1"},
        "fields": {"temperature": 23.5},
        "timestamp": 1718000000000000000
    }
    resp = client.post("/input", json=data)
    assert_condition(resp.status_code == 200)
    assert_condition(resp.json()["status"] == "success")
    backend.write_line_protocol.assert_called_once_with(
        "sensor_data,location=factory1 temperature=23.5 1718000000000000000",
        precision="nanosecond",
    )

def test_receive_data_core_down(monkeypatch):
    backend = mock.Mock()
    backend.check_health.side_effect = main.InfluxDB3Error("Core unavailable")
    monkeypatch.setattr(main, "get_influxdb3_backend", lambda: backend)
    data = {
        "topic": "sensor_data",
        "tags": {"location": "factory1"},
        "fields": {"temperature": 23.5},
        "timestamp": 1718000000000000000
    }
    resp = client.post("/input", json=data)
    assert_condition(resp.status_code == 503)
    assert_condition(resp.json()["detail"] == "InfluxDB 3 Core is not running")


def test_ingestion_rejects_writes_until_processing_is_ready(monkeypatch):
    main.processing_ready = False

    input_response = client.post("/input", json={"topic": "sensor", "fields": {"temperature": 20}})
    line_response = client.post("/api/v3/write_lp?db=datain", content="sensor temperature=20i")

    assert_condition(input_response.status_code == 503)
    assert_condition(line_response.status_code == 503)


def test_receive_data_preserves_core_client_error(monkeypatch):
    backend = mock.Mock()
    backend.write_line_protocol.side_effect = main.InfluxDB3Error("invalid write", status_code=400)
    monkeypatch.setattr(main, "get_influxdb3_backend", lambda: backend)

    response = client.post("/input", json={"topic": "sensor", "fields": {"temperature": 20}})

    assert_condition(response.status_code == 400)


def test_receive_line_protocol_forwards_to_core(monkeypatch):
    backend = mock.Mock()
    backend.database = "datain"
    backend.write_line_protocol.side_effect = lambda *args, **kwargs: assert_condition(not main.config_lock.locked())
    monkeypatch.setattr(main, "get_influxdb3_backend", lambda: backend)
    line = "wind-turbine-data,source=test wind_speed=8.83 1718000000000000000"

    resp = client.post(
        "/api/v3/write_lp?db=datain&precision=nanosecond&no_sync=true",
        content=line,
    )

    assert_condition(resp.status_code == 204)
    backend.write_line_protocol.assert_called_once_with(
        line,
        database="datain",
        precision="nanosecond",
        accept_partial=True,
        no_sync=True,
    )


def test_concurrent_writes_drain_before_configuration(monkeypatch):
    backend = mock.Mock()
    backend.database = "datain"
    monkeypatch.setattr(main, "get_influxdb3_backend", lambda: backend)
    both_writes_started = threading.Event()
    release_writes = threading.Event()
    configure_started = threading.Event()
    release_configuration = threading.Event()
    write_count = 0
    write_count_lock = threading.Lock()
    thread_errors = []

    def block_write(*args, **kwargs):
        nonlocal write_count
        with write_count_lock:
            write_count += 1
            if write_count == 2:
                both_writes_started.set()
        if not release_writes.wait(timeout=5):
            raise AssertionError("Timed out waiting to release concurrent writes")

    def block_configuration(*args, **kwargs):
        configure_started.set()
        if not release_configuration.wait(timeout=5):
            raise AssertionError("Timed out waiting to release configuration")

    backend.write_line_protocol.side_effect = block_write
    backend.configure_plugin.side_effect = block_configuration

    def write():
        try:
            main._write_line_protocol_when_ready("sensor temperature=20i", database="datain")
        except Exception as error:
            thread_errors.append(error)

    def configure():
        try:
            main.apply_configuration({"plugin": {"name": "replacement"}})
        except Exception as error:
            thread_errors.append(error)

    write_threads = [threading.Thread(target=write) for _ in range(2)]
    configuration_thread = threading.Thread(target=configure)
    try:
        for thread in write_threads:
            thread.start()
        assert_condition(both_writes_started.wait(timeout=3), "Writes did not overlap")

        configuration_thread.start()
        with main.write_condition:
            reconfiguration_started = main.write_condition.wait_for(
                lambda: not main.processing_ready,
                timeout=3,
            )
        assert_condition(reconfiguration_started, "Configuration did not stop write admission")
        assert_condition(not configure_started.is_set(), "Configuration started before writes drained")
        with pytest.raises(main.HTTPException) as error:
            main._write_line_protocol_when_ready("sensor temperature=21i", database="datain")
        assert_condition(error.value.status_code == 503)

        release_writes.set()
        assert_condition(configure_started.wait(timeout=3), "Configuration did not start after writes drained")
        with pytest.raises(main.HTTPException) as error:
            main._write_line_protocol_when_ready("sensor temperature=22i", database="datain")
        assert_condition(error.value.status_code == 503)
        release_configuration.set()
    finally:
        release_writes.set()
        release_configuration.set()
        for thread in write_threads:
            thread.join(timeout=5)
        if configuration_thread.ident is not None:
            configuration_thread.join(timeout=5)

    assert_condition(not any(thread.is_alive() for thread in write_threads), "Write threads did not finish")
    assert_condition(not configuration_thread.is_alive(), "Configuration thread did not finish")
    assert_condition(not thread_errors, str(thread_errors))
    assert_condition(main.processing_ready is True)


@pytest.mark.asyncio
async def test_receive_line_protocol_rechecks_readiness_after_body_read(monkeypatch):
    backend = mock.Mock()
    backend.database = "datain"
    monkeypatch.setattr(main, "get_influxdb3_backend", lambda: backend)

    class RequestPausedDuringBody:
        headers = {}

        async def body(self):
            main.processing_ready = False
            return b"sensor temperature=20i"

    with pytest.raises(main.HTTPException) as error:
        await main.receive_line_protocol(
            RequestPausedDuringBody(),
            db="datain",
            precision="auto",
            accept_partial=True,
            no_sync=False,
        )

    assert_condition(error.value.status_code == 503)
    backend.write_line_protocol.assert_not_called()


def test_receive_line_protocol_preserves_core_client_error(monkeypatch):
    backend = mock.Mock()
    backend.write_line_protocol.side_effect = main.InfluxDB3Error("invalid write", status_code=400)
    monkeypatch.setattr(main, "get_influxdb3_backend", lambda: backend)

    response = client.post("/api/v3/write_lp?db=datain", content="invalid")

    assert_condition(response.status_code == 400)

def test_receive_gzip_line_protocol_forwards_to_core(monkeypatch):
    backend = mock.Mock()
    backend.database = "datain"
    monkeypatch.setattr(main, "get_influxdb3_backend", lambda: backend)
    line = "wind-turbine-data,source=test wind_speed=8.83 1718000000000000000"

    resp = client.post(
        "/api/v3/write_lp?db=datain",
        content=gzip.compress(line.encode("utf-8")),
        headers={"Content-Encoding": "gzip"},
    )

    assert_condition(resp.status_code == 204)
    backend.write_line_protocol.assert_called_once_with(
        line,
        database="datain",
        precision="auto",
        accept_partial=True,
        no_sync=False,
    )


def test_get_config(monkeypatch):
    resp = client.get("/config")
    assert_condition(resp.status_code == 200)
    assert_condition(resp.json() == main.config)

def test_get_config_with_restart(monkeypatch):
    called = {}
    def fake_restart():
        called["restart"] = True
    monkeypatch.setattr(main, "restart_influxdb3", fake_restart)
    resp = client.get("/config?restart=true&plugin=1")
    assert_condition(resp.status_code == 200)
    assert_condition(resp.json() == {"plugin": main.config["plugin"]})
    assert_condition(called["restart"] is True)

def test_json_to_line_protocol_tags():
    dp = main.DataPoint(
        topic="test",
        tags={"a": "b", "c": "d"},
        fields={"x": 1, "y": 2},
        timestamp=1234567890
    )
    line = main.json_to_line_protocol(dp)
    assert_condition(line.startswith("test,a=b,c=d x=1,y=2 1234567890"))

def test_json_to_line_protocol_no_tags():
    dp = main.DataPoint(
        topic="test",
        fields={"x": 1},
        timestamp=123
    )
    line = main.json_to_line_protocol(dp)
    assert_condition(line == "test x=1 123")


def test_receive_alert_success(monkeypatch):
    # Patch OpcuaAlerts and its methods
    mock_opcua_alerts = mock.Mock()
    mock_instance = mock.Mock()
    monkeypatch.setitem(sys.modules, "opcua_alerts", mock.Mock())
    mock_instance.opcua_server = main.config["alerts"]["opcua"]["opcua_server"]
    mock_instance.node_id = main.config["alerts"]["opcua"]["node_id"]
    mock_instance.namespace = main.config["alerts"]["opcua"]["namespace"]
    mock_instance.is_connected = mock.AsyncMock(return_value=True)
    mock_instance.send_alert_to_opcua = mock.AsyncMock()
    mock_instance.initialize_opcua = mock.AsyncMock()
    mock_opcua_alerts.return_value = mock_instance
    monkeypatch.setattr(main, "OpcuaAlerts", mock_opcua_alerts)
    # Ensure global is None to trigger initialization
    main.OPCUA_SEND_ALERT = None
    alert_data = {"alert": "test message"}
    resp = client.post("/opcua_alerts", json=alert_data)
    assert_condition(resp.status_code == 200)
    assert_condition(resp.json()["status"] == "success")
    assert_condition(resp.json()["message"] == "Alert received")
    mock_instance.initialize_opcua.assert_awaited()
    mock_instance.send_alert_to_opcua.assert_awaited()

def test_receive_alert_reinitialize_on_server_change(monkeypatch):
    # Existing OPCUA_SEND_ALERT with different server triggers re-init
    mock_opcua_alerts = mock.Mock()
    mock_instance = mock.Mock()
    monkeypatch.setitem(sys.modules, "opcua_alerts", mock.Mock())
    mock_instance.opcua_server = "wrong_server"
    mock_instance.node_id = main.config["alerts"]["opcua"]["node_id"]
    mock_instance.namespace = main.config["alerts"]["opcua"]["namespace"]
    mock_instance.is_connected = mock.AsyncMock(return_value=True)
    mock_instance.send_alert_to_opcua = mock.AsyncMock()
    mock_instance.initialize_opcua = mock.AsyncMock()
    mock_opcua_alerts.return_value = mock_instance
    monkeypatch.setattr(main, "OpcuaAlerts", mock_opcua_alerts)
    main.OPCUA_SEND_ALERT = mock_instance
    alert_data = {"alert": "test message"}
    resp = client.post("/opcua_alerts", json=alert_data)
    assert_condition(resp.status_code == 200)
    mock_instance.initialize_opcua.assert_awaited()
    mock_instance.send_alert_to_opcua.assert_awaited()

def test_receive_alert_reinitialize_on_not_connected(monkeypatch):
    # Existing OPCUA_SEND_ALERT not connected triggers re-init
    mock_opcua_alerts = mock.Mock()
    mock_instance = mock.Mock()
    monkeypatch.setitem(sys.modules, "opcua_alerts", mock.Mock())
    mock_instance.opcua_server = main.config["alerts"]["opcua"]["opcua_server"]
    mock_instance.node_id = main.config["alerts"]["opcua"]["node_id"]
    mock_instance.namespace = main.config["alerts"]["opcua"]["namespace"]
    mock_instance.is_connected = mock.AsyncMock(return_value=False)
    mock_instance.send_alert_to_opcua = mock.AsyncMock()
    mock_instance.initialize_opcua = mock.AsyncMock()
    mock_opcua_alerts.return_value = mock_instance
    monkeypatch.setattr(main, "OpcuaAlerts", mock_opcua_alerts)
    main.OPCUA_SEND_ALERT = mock_instance
    alert_data = {"alert": "test message"}
    resp = client.post("/opcua_alerts", json=alert_data)
    assert_condition(resp.status_code == 200)
    mock_instance.initialize_opcua.assert_awaited()
    mock_instance.send_alert_to_opcua.assert_awaited()

def test_receive_alert_update_node_id_and_namespace(monkeypatch):
    # Should update node_id and namespace if different
    mock_opcua_alerts = mock.Mock()
    mock_instance = mock.Mock()
    monkeypatch.setitem(sys.modules, "opcua_alerts", mock.Mock())
    mock_instance.opcua_server = main.config["alerts"]["opcua"]["opcua_server"]
    mock_instance.node_id = "old_node"
    mock_instance.namespace = 999
    mock_instance.is_connected = mock.AsyncMock(return_value=True)
    mock_instance.send_alert_to_opcua = mock.AsyncMock()
    mock_instance.initialize_opcua = mock.AsyncMock()
    mock_opcua_alerts.return_value = mock_instance
    monkeypatch.setattr(main, "OpcuaAlerts", mock_opcua_alerts)
    main.OPCUA_SEND_ALERT = mock_instance
    alert_data = {"alert": "test message"}
    resp = client.post("/opcua_alerts", json=alert_data)
    assert_condition(resp.status_code == 200)
    assert_condition(mock_instance.node_id == main.config["alerts"]["opcua"]["node_id"])
    assert_condition(mock_instance.namespace == main.config["alerts"]["opcua"]["namespace"])

def test_receive_alert_opcua_not_configured(monkeypatch):
    # Remove opcua from config
    main.config["alerts"] = {}
    alert_data = {"alert": "test message"}
    resp = client.post("/opcua_alerts", json=alert_data)
    assert_condition(resp.status_code == 400)
    assert_condition("OPC UA alerts are not configured" in resp.json()["detail"])

def test_receive_alert_initialize_opcua_fails(monkeypatch):
    # Simulate exception during initialize_opcua
    mock_opcua_alerts = mock.Mock()
    mock_instance = mock.Mock()
    monkeypatch.setitem(sys.modules, "opcua_alerts", mock.Mock())
    mock_instance.opcua_server = "wrong"
    mock_instance.is_connected = mock.AsyncMock(return_value=False)
    mock_instance.initialize_opcua = mock.AsyncMock(side_effect=Exception("init fail"))
    mock_opcua_alerts.return_value = mock_instance
    monkeypatch.setattr(main, "OpcuaAlerts", mock_opcua_alerts)
    main.OPCUA_SEND_ALERT = None
    # Restore config for alerts
    main.config["alerts"] = {"opcua": {"opcua_server": "opc.tcp://localhost:4840", "node_id": "ns=2;i=2", "namespace": 2}}
    alert_data = {"alert": "test message"}
    resp = client.post("/opcua_alerts", json=alert_data)
    assert_condition(resp.status_code == 500)
    assert_condition("Failed to initialize OPC UA client" in resp.json()["detail"])

def test_receive_alert_send_alert_fails(monkeypatch):
    # Simulate exception during send_alert_to_opcua
    mock_opcua_alerts = mock.Mock()
    mock_instance = mock.Mock()
    monkeypatch.setitem(sys.modules, "opcua_alerts", mock.Mock())
    mock_instance.opcua_server = main.config["alerts"]["opcua"]["opcua_server"]
    mock_instance.node_id = main.config["alerts"]["opcua"]["node_id"]
    mock_instance.namespace = main.config["alerts"]["opcua"]["namespace"]
    mock_instance.is_connected = mock.AsyncMock(return_value=True)
    mock_instance.initialize_opcua = mock.AsyncMock()
    mock_instance.send_alert_to_opcua = mock.AsyncMock(side_effect=Exception("send fail"))
    mock_opcua_alerts.return_value = mock_instance
    monkeypatch.setattr(main, "OpcuaAlerts", mock_opcua_alerts)
    main.OPCUA_SEND_ALERT = None
    alert_data = {"alert": "test message"}
    resp = client.post("/opcua_alerts", json=alert_data)
    assert_condition(resp.status_code == 500)
    assert_condition("Failed to send alert" in resp.json()["detail"])

def test_post_config_applies_and_persists_before_success(monkeypatch):
    monkeypatch.setattr(main, "check_plugin_package", lambda *args: True)
    backend = mock_backend(monkeypatch)
    data = {
        "plugin": {"name": "plugin_name", "models": "model_name"},
        "alerts": {"opcua": {"opcua_server": "opc.tcp://localhost:4840", "node_id": "ns=2;i=2", "namespace": 2}}
    }
    resp = client.post("/config", json=data)
    assert_condition(resp.status_code == 200)
    assert_condition(resp.json()["status"] == "success")
    assert_condition(main.config["plugin"]["name"] == "plugin_name")
    assert_condition("opcua" in main.config["alerts"])
    assert_condition(main.CONFIG_FILE_PATH.is_file())
    assert_condition(main.processing_ready is True)
    backend.configure_plugin.assert_called_once()
    assert_condition(backend.configure_plugin.call_args.kwargs["previous_config"]["plugin"]["name"] == "plugin_name")

def test_post_config_alerts_optional(monkeypatch):
    monkeypatch.setattr(main, "check_plugin_package", lambda *args: True)
    mock_backend(monkeypatch)
    data = {
        "plugin": {"name": "plugin_name", "models": "model_name"}
        # alerts omitted
    }
    resp = client.post("/config", json=data)
    assert_condition(resp.status_code == 200)
    assert_condition(resp.json()["status"] == "success")
    assert_condition(main.config["plugin"]["models"] == "model_name")

def test_post_config_rejects_missing_plugin_name():
    response = client.post("/config", json={"plugin": {}})
    assert_condition(response.status_code == 422)
    assert_condition("Missing key 'name' in plugin" in response.json()["detail"])


def test_post_config_apply_failure_does_not_replace_active_config(monkeypatch):
    backend = mock_backend(monkeypatch)
    backend.configure_plugin.side_effect = main.InfluxDB3Error("Core unavailable")
    monkeypatch.setattr(main, "check_plugin_package", lambda *args: True)
    previous_config_data = {
        "plugin": {"name": "plugin_name", "models": "model_name"},
        "alerts": {"opcua": {"node_id": "ns=2;i=2"}},
    }
    main.config.clear()
    main.config.update(previous_config_data)
    main.store_config(previous_config_data)

    response = client.post("/config", json={"plugin": {"name": "replacement"}})

    assert_condition(response.status_code == 502)
    assert_condition(main.config == previous_config_data)
    assert_condition(json.loads(main.CONFIG_FILE_PATH.read_text()) == previous_config_data)
    assert_condition(main.processing_ready is False)


def test_startup_restores_persisted_configuration(monkeypatch):
    backend = mock_backend(monkeypatch)
    saved_config = {"plugin": {"name": "plugin_name", "models": "model_name"}}
    main.store_config(saved_config)
    main.config.clear()
    main.processing_ready = False

    main.restore_saved_configuration()

    assert_condition(main.config == saved_config)
    assert_condition(main.processing_ready is True)
    backend.configure_plugin.assert_called_once()



