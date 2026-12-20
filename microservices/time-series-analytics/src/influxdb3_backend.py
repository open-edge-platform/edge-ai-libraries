# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import json
import logging
import os
from pathlib import Path
import tempfile

import requests


logger = logging.getLogger(__name__)


class InfluxDB3Error(RuntimeError):
    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


class InfluxDB3Backend:
    def __init__(self, base_url=None, token=None, database=None):
        self.base_url = (base_url or os.getenv("INFLUXDB3_URL", "http://localhost:8181")).rstrip("/")
        self.token = token or self._read_token()
        self.database = database or os.getenv("INFLUXDB_DBNAME", "datain")
        retention_period = os.getenv("INFLUXDB3_RETENTION_PERIOD")
        self.retention_period = (
            retention_period.strip()
            if retention_period and retention_period.strip().lower() != "none"
            else None
        )

    @staticmethod
    def _read_token():
        token = os.getenv("INFLUXDB3_AUTH_TOKEN")
        if token:
            return token

        token_path = os.getenv("INFLUXDB3_ADMIN_TOKEN_FILE", "/run/secrets/admin-token")
        try:
            with open(token_path, "r", encoding="utf-8") as token_file:
                token = json.load(token_file).get("token")
        except (OSError, json.JSONDecodeError) as error:
            raise InfluxDB3Error(f"Unable to load InfluxDB 3 admin token from {token_path}") from error
        if not token:
            raise InfluxDB3Error(f"No token found in {token_path}")
        return token

    def request(self, method, path, *, params=None, json_body=None, data=None, timeout=30):
        try:
            response = requests.request(
                method,
                f"{self.base_url}{path}",
                params=params,
                json=json_body,
                data=data,
                headers={
                    "Authorization": f"Bearer {self.token}",
                    "Content-Type": "application/json" if json_body is not None else "text/plain",
                },
                timeout=timeout,
            )
        except requests.RequestException as error:
            raise InfluxDB3Error(f"InfluxDB 3 request failed: {error}") from error
        return response

    def check_health(self):
        response = self.request("GET", "/health", timeout=3)
        if response.status_code != 200:
            raise InfluxDB3Error(f"InfluxDB 3 health check failed: HTTP {response.status_code}")
        return response

    def write_line_protocol(
        self,
        line_protocol,
        database=None,
        precision="auto",
        accept_partial=True,
        no_sync=False,
    ):
        response = self.request(
            "POST",
            "/api/v3/write_lp",
            params={
                "db": database or self.database,
                "precision": precision,
                "accept_partial": str(accept_partial).lower(),
                "no_sync": str(no_sync).lower(),
            },
            data=line_protocol,
        )
        if response.status_code != 204:
            raise InfluxDB3Error(
                f"InfluxDB 3 write failed: HTTP {response.status_code}: {response.text}",
                status_code=response.status_code,
            )
        return response

    def ensure_database(self, database=None):
        name = database or self.database
        database_config = {"db": name}
        if self.retention_period is not None:
            database_config["retention_period"] = self.retention_period
        response = self.request(
            "POST",
            "/api/v3/configure/database",
            json_body=database_config,
        )
        if response.status_code not in (200, 409):
            raise InfluxDB3Error(f"InfluxDB 3 database setup failed: HTTP {response.status_code}: {response.text}")

    def _trigger_call(self, method, path, *, params=None, json_body=None, allow_missing=False):
        response = self.request(method, path, params=params, json_body=json_body)
        if allow_missing and response.status_code == 404:
            return response
        if response.status_code not in (200, 201, 204):
            raise InfluxDB3Error(f"InfluxDB 3 trigger setup failed: HTTP {response.status_code}: {response.text}")
        return response

    def configure_plugin(self, config, sample_app=None, previous_config=None):
        plugin_config = config.get("plugin") or {}
        plugin_name = plugin_config.get("name")
        if not isinstance(plugin_name, str) or not plugin_name:
            raise InfluxDB3Error("The plugin.name config value is required")

        is_batch = plugin_name.endswith("_batch")
        base_name = plugin_name.removesuffix("_batch") if is_batch else plugin_name
        trigger_name = plugin_name
        alternate_name = base_name if is_batch else f"{base_name}_batch"
        batch_window = os.getenv("BATCH_WINDOW") or "20m"
        trigger_specification = f"every:{batch_window}" if is_batch else os.getenv(
            "INFLUXDB3_TRIGGER_SPEC"
        ) or "table:point_data"
        package_name = sample_app or os.getenv("SAMPLE_APP", plugin_name)
        plugin_root = Path(os.getenv("TMPDIR") or tempfile.gettempdir()) / package_name
        package_path = "plugin"
        plugin_filename = f"{package_name}/{package_path}"

        self.ensure_database()

        requirements_path = plugin_root / package_path / "requirements.txt"
        if requirements_path.is_file():
            response = self.request(
                "POST",
                "/api/v3/configure/plugin_environment/install_requirements",
                json_body={"requirements_location": str(requirements_path)},
                timeout=int(os.getenv("INFLUXDB3_PACKAGE_INSTALL_TIMEOUT", "1800")),
            )
            if response.status_code != 200:
                raise InfluxDB3Error(
                    f"InfluxDB 3 dependency installation failed: HTTP {response.status_code}: {response.text}"
                )

        def remove_trigger(name):
            self._trigger_call(
                "POST",
                "/api/v3/configure/processing_engine_trigger/disable",
                params={"db": self.database, "trigger_name": name},
                allow_missing=True,
            )
            self._trigger_call(
                "DELETE",
                "/api/v3/configure/processing_engine_trigger",
                params={"db": self.database, "trigger_name": name, "force": "true"},
                allow_missing=True,
            )

        trigger_arguments = {}
        model_name = plugin_config.get("models")
        if model_name:
            trigger_arguments["model_path"] = str(plugin_root / "models" / model_name)
        device = plugin_config.get("device")
        if device:
            device_value = str(device).lower()
            trigger_arguments["device"] = "auto" if device_value == "cpu" else device_value
        mqtt_config = (config.get("alerts") or {}).get("mqtt") or {}
        if mqtt_config:
            trigger_arguments.update({
                "mqtt_host": str(mqtt_config.get("mqtt_broker_host", "ia-mqtt-broker")),
                "mqtt_port": str(mqtt_config.get("mqtt_broker_port", 1883)),
                "mqtt_topic": str(mqtt_config.get("mqtt_topic") or "alerts/wind_turbine"),
                "mqtt_qos": "1",
            })
            if mqtt_config.get("tls_ca"):
                trigger_arguments["mqtt_tls_ca"] = str(mqtt_config["tls_ca"])
        opcua_config = (config.get("alerts") or {}).get("opcua") or {}
        if opcua_config:
            trigger_arguments["opcua_url"] = os.getenv(
                "INFLUXDB3_OPCUA_ALERT_URL",
                "http://ia-time-series-analytics-microservice:5000/opcua_alerts",
            )

        if os.getenv("ENABLE_BENCHMARKING", "false").lower() == "true":
            benchmark_total_pts = int(os.getenv("BENCHMARK_TOTAL_PTS", "0"))
            if benchmark_total_pts > 0:
                trigger_arguments["benchmark_total_pts"] = str(benchmark_total_pts)

        previous_plugin = (previous_config or {}).get("plugin") or {}
        previous_name = previous_plugin.get("name")
        previous_names = set()
        if isinstance(previous_name, str) and previous_name:
            previous_is_batch = previous_name.endswith("_batch")
            previous_base = previous_name.removesuffix("_batch") if previous_is_batch else previous_name
            previous_names = {
                previous_name,
                previous_base if previous_is_batch else f"{previous_base}_batch",
            }

        try:
            remove_trigger(trigger_name)
            self._trigger_call(
                "POST",
                "/api/v3/configure/processing_engine_trigger",
                json_body={
                    "db": self.database,
                    "disabled": True,
                    "plugin_filename": plugin_filename,
                    "trigger_name": trigger_name,
                    "trigger_specification": trigger_specification,
                    "trigger_arguments": trigger_arguments,
                    "trigger_settings": {"error_behavior": "log", "run_async": False},
                },
            )
            self._trigger_call(
                "POST",
                "/api/v3/configure/processing_engine_trigger/enable",
                params={"db": self.database, "trigger_name": trigger_name},
            )
            for name in (previous_names | {alternate_name}) - {trigger_name}:
                remove_trigger(name)
        except Exception:
            try:
                remove_trigger(trigger_name)
            except Exception:
                logger.exception("Failed to clean up trigger %s after plugin setup failure", trigger_name)
            if previous_config:
                try:
                    self.configure_plugin(previous_config, sample_app)
                except Exception:
                    logger.exception("Failed to restore previous trigger %s after plugin setup failure", previous_name)
            raise

        return {"trigger_name": trigger_name, "trigger_specification": trigger_specification}