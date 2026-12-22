# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Shared MQTT alert publisher for the Time Series Analytics service."""

import logging
from threading import Event, Lock

import paho.mqtt.client as mqtt

logger = logging.getLogger(__name__)


class MqttAlerts:
    """Maintain a reusable MQTT connection for configured alert delivery."""

    def __init__(self):
        self._client = None
        self._connection_settings = None
        self._mqtt_config = None
        self._lock = Lock()

    def configure(self, mqtt_config):
        """Update broker settings and reset the connection when they change."""
        with self._lock:
            if not mqtt_config:
                self._mqtt_config = None
                self._connection_settings = None
                self._disconnect()
                return

            host = str(mqtt_config.get("mqtt_broker_host", "ia-mqtt-broker")).strip()
            port = int(mqtt_config.get("mqtt_broker_port", 1883))
            tls_ca = mqtt_config.get("tls_ca")
            if not host:
                raise ValueError("MQTT broker host must not be empty")

            settings = (host, port, tls_ca)
            if settings != self._connection_settings:
                self._disconnect()
                self._connection_settings = settings
            self._mqtt_config = dict(mqtt_config)

    def publish_alerts(self, messages):
        """Publish a batch of alert messages using the configured broker."""
        if not messages:
            return

        with self._lock:
            if not self._mqtt_config or not self._connection_settings:
                raise RuntimeError("MQTT alerts are not configured in the service")

            if self._client is None or not self._client.is_connected():
                self._disconnect()
                self._connect()

            topic = self._mqtt_config.get("mqtt_topic") or "alerts/wind_turbine"
            qos = int(self._mqtt_config.get("mqtt_qos", 1))
            if qos not in (0, 1, 2):
                raise ValueError("MQTT QoS must be 0, 1, or 2")

            for message in messages:
                result = self._client.publish(topic, message, qos=qos)
                if result.rc != mqtt.MQTT_ERR_SUCCESS:
                    raise RuntimeError(f"MQTT publication failed with code {result.rc}")
                result.wait_for_publish(timeout=5)
                if not result.is_published():
                    raise TimeoutError("MQTT publication did not complete")

        logger.info("Published %d MQTT alert(s) to %s", len(messages), topic)

    def close(self):
        """Close the MQTT connection, if one is active."""
        with self._lock:
            self._disconnect()

    def _connect(self):
        host, port, tls_ca = self._connection_settings
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        connected = Event()
        connection_error = []

        def on_connect(_client, _userdata, _flags, reason_code, _properties):
            if reason_code.is_failure:
                connection_error.append(str(reason_code))
            connected.set()

        client.on_connect = on_connect
        if tls_ca:
            client.tls_set(ca_certs=tls_ca)
        try:
            client.connect(host, port, keepalive=10)
            client.loop_start()
            if not connected.wait(timeout=5):
                raise TimeoutError("Timed out connecting to MQTT broker")
            if connection_error:
                raise RuntimeError(f"MQTT broker rejected connection: {connection_error[0]}")
        except Exception:
            client.disconnect()
            client.loop_stop()
            raise
        self._client = client

    def _disconnect(self):
        client, self._client = self._client, None
        if client is not None:
            client.disconnect()
            client.loop_stop()