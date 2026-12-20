# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from influxdb3_backend import InfluxDB3Backend, InfluxDB3Error


class InfluxDB3BackendTests(unittest.TestCase):
    def setUp(self):
        self.backend = InfluxDB3Backend(
            base_url="http://localhost:8181",
            token="test-token",
            database="datain",
        )
        self.backend.retention_period = None

    @patch("influxdb3_backend.requests.request")
    def test_write_line_protocol_uses_v3_endpoint_and_token(self, request):
        request.return_value = Mock(status_code=204)

        self.backend.write_line_protocol("wind-turbine-data wind_speed=8.83 123")

        self.assertEqual(request.call_args.args, ("POST", "http://localhost:8181/api/v3/write_lp"))
        self.assertEqual(
            request.call_args.kwargs["params"],
            {
                "db": "datain",
                "precision": "auto",
                "accept_partial": "true",
                "no_sync": "false",
            },
        )
        self.assertEqual(request.call_args.kwargs["headers"]["Authorization"], "Bearer test-token")

    @patch("influxdb3_backend.requests.request")
    def test_write_line_protocol_preserves_core_error_status(self, request):
        request.return_value = Mock(status_code=400, text="invalid line protocol")

        with self.assertRaises(InfluxDB3Error) as context:
            self.backend.write_line_protocol("invalid")

        self.assertEqual(context.exception.status_code, 400)

    @patch("influxdb3_backend.requests.request")
    def test_stream_config_creates_table_trigger_and_disables_batch(self, request):
        request.return_value = Mock(status_code=200, text="")

        with patch.dict("os.environ", {"INFLUXDB3_TRIGGER_SPEC": ""}):
            result = self.backend.configure_plugin(
                {"plugin": {"name": "windturbine_anomaly_detector", "models": "model.pkl"}},
                sample_app="wind-turbine-anomaly-detection",
            )

        self.assertEqual(result["trigger_specification"], "table:point_data")
        calls = request.call_args_list
        database_call = next(
            item for item in calls
            if item.args[0] == "POST" and item.args[1].endswith("/api/v3/configure/database")
        )
        self.assertEqual(database_call.kwargs["json"], {"db": "datain"})
        self.assertIn(
            call(
                "POST",
                "http://localhost:8181/api/v3/configure/processing_engine_trigger/disable",
                params={"db": "datain", "trigger_name": "windturbine_anomaly_detector_batch"},
                json=None,
                data=None,
                headers=unittest.mock.ANY,
                timeout=30,
            ),
            calls,
        )
        create_call = next(
            item for item in calls
            if item.args[0] == "POST" and item.args[1] == "http://localhost:8181/api/v3/configure/processing_engine_trigger"
        )
        self.assertEqual(create_call.kwargs["json"]["trigger_specification"], "table:point_data")
        self.assertEqual(
            create_call.kwargs["json"]["plugin_filename"],
            "wind-turbine-anomaly-detection/plugin",
        )
        self.assertEqual(create_call.kwargs["json"]["trigger_arguments"]["model_path"],
                         "/tmp/wind-turbine-anomaly-detection/models/model.pkl")

    @patch("influxdb3_backend.requests.request")
    def test_plugin_paths_use_configured_tmpdir(self, request):
        request.return_value = Mock(status_code=200, text="")

        with patch.dict("os.environ", {"TMPDIR": "/var/lib/influxdb3/plugins"}), \
                patch("influxdb3_backend.Path.is_file", return_value=True):
            self.backend.configure_plugin(
                {"plugin": {"name": "windturbine_anomaly_detector", "models": "model.pkl"}},
                sample_app="wind-turbine-anomaly-detection",
            )

        install_call = next(
            item for item in request.call_args_list
            if item.args[1].endswith("install_requirements")
        )
        create_call = next(
            item for item in request.call_args_list
            if item.args[0] == "POST"
            and item.args[1] == "http://localhost:8181/api/v3/configure/processing_engine_trigger"
        )
        plugin_root = Path("/var/lib/influxdb3/plugins/wind-turbine-anomaly-detection")
        self.assertEqual(
            install_call.kwargs["json"]["requirements_location"],
            str(plugin_root / "plugin" / "requirements.txt"),
        )
        self.assertEqual(
            create_call.kwargs["json"]["trigger_arguments"]["model_path"],
            str(plugin_root / "models" / "model.pkl"),
        )

    @patch("influxdb3_backend.requests.request")
    def test_batch_config_uses_batch_window_environment_variable(self, request):
        request.return_value = Mock(status_code=200, text="")

        with patch.dict("os.environ", {"BATCH_WINDOW": "7m"}):
            self.backend.configure_plugin(
                {"plugin": {"name": "windturbine_anomaly_detector_batch"}},
                sample_app="wind-turbine-anomaly-detection",
            )

        create_call = next(
            item for item in request.call_args_list
            if item.args[0] == "POST" and item.args[1].endswith("processing_engine_trigger")
        )
        self.assertEqual(create_call.kwargs["json"]["trigger_specification"], "every:7m")

    @patch("influxdb3_backend.requests.request")
    def test_replacing_plugin_removes_previous_trigger_after_enabling_new(self, request):
        request.return_value = Mock(status_code=200, text="")

        self.backend.configure_plugin(
            {"plugin": {"name": "new_plugin"}},
            previous_config={"plugin": {"name": "old_plugin"}},
        )

        calls = request.call_args_list
        new_enable_index = next(
            index for index, item in enumerate(calls)
            if item.args[1].endswith("processing_engine_trigger/enable")
            and item.kwargs["params"]["trigger_name"] == "new_plugin"
        )
        old_disable_index = next(
            index for index, item in enumerate(calls)
            if item.args[1].endswith("processing_engine_trigger/disable")
            and item.kwargs["params"]["trigger_name"] == "old_plugin"
        )

        self.assertGreater(old_disable_index, new_enable_index)

    @patch("influxdb3_backend.requests.request")
    def test_stream_config_passes_benchmark_point_limit(self, request):
        request.return_value = Mock(status_code=200, text="")

        with patch.dict("os.environ", {
            "ENABLE_BENCHMARKING": "true",
            "BENCHMARK_TOTAL_PTS": "500",
        }):
            self.backend.configure_plugin(
                {"plugin": {"name": "windturbine_anomaly_detector"}},
                sample_app="wind-turbine-anomaly-detection",
            )

        create_call = next(
            item for item in request.call_args_list
            if item.args[0] == "POST" and item.args[1] == "http://localhost:8181/api/v3/configure/processing_engine_trigger"
        )
        self.assertEqual(
            create_call.kwargs["json"]["trigger_arguments"]["benchmark_total_pts"],
            "500",
        )

    @patch("influxdb3_backend.requests.request")
    def test_stream_config_honors_sample_plugin_and_trigger_overrides(self, request):
        request.return_value = Mock(status_code=200, text="")

        with patch.dict("os.environ", {"INFLUXDB3_TRIGGER_SPEC": "table:wind-turbine-data"}):
            result = self.backend.configure_plugin(
                {
                    "plugin": {"name": "windturbine_anomaly_detector"},
                    "alerts": {
                        "mqtt": {
                            "mqtt_broker_host": "secure-broker",
                            "mqtt_broker_port": 8883,
                            "mqtt_topic": "factory/temperature/alerts",
                            "tls_ca": "/run/secrets/ca_certificate.pem",
                        }
                    },
                },
                sample_app="wind-turbine-anomaly-detection",
            )

        create_call = next(
            item for item in request.call_args_list
            if item.args[0] == "POST" and item.args[1].endswith("processing_engine_trigger")
        )
        self.assertEqual(result["trigger_specification"], "table:wind-turbine-data")
        self.assertEqual(
            create_call.kwargs["json"]["plugin_filename"],
            "wind-turbine-anomaly-detection/plugin",
        )
        self.assertEqual(
            create_call.kwargs["json"]["trigger_arguments"]["mqtt_tls_ca"],
            "/run/secrets/ca_certificate.pem",
        )
        self.assertEqual(
            create_call.kwargs["json"]["trigger_arguments"]["mqtt_topic"],
            "factory/temperature/alerts",
        )


if __name__ == "__main__":
    unittest.main()