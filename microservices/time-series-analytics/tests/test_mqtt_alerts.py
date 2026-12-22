# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from mqtt_alerts import MqttAlerts


class MqttAlertsTests(unittest.TestCase):
    @patch("mqtt_alerts.mqtt.Client")
    def test_publish_alerts_reuses_configured_client(self, client_factory):
        client = Mock()
        client.is_connected.return_value = True
        client.publish.return_value = Mock(rc=0, is_published=Mock(return_value=True))

        def start_loop():
            client.on_connect(client, None, None, SimpleNamespace(is_failure=False), None)

        client.loop_start.side_effect = start_loop
        client_factory.return_value = client
        alerts = MqttAlerts()
        alerts.configure({
            "mqtt_broker_host": "broker",
            "mqtt_broker_port": 1883,
            "mqtt_topic": "alerts/test",
            "mqtt_qos": 1,
        })

        alerts.publish_alerts(["first", "second"])
        alerts.publish_alerts(["third"])

        client_factory.assert_called_once()
        self.assertEqual(client.publish.call_count, 3)
        client.publish.assert_any_call("alerts/test", "first", qos=1)
        client.publish.assert_any_call("alerts/test", "third", qos=1)

    @patch("mqtt_alerts.mqtt.Client")
    def test_config_change_disconnects_previous_client(self, client_factory):
        client = Mock()
        client.is_connected.return_value = True
        client.publish.return_value = Mock(rc=0, is_published=Mock(return_value=True))
        shutdown_order = []
        client.disconnect.side_effect = lambda: shutdown_order.append("disconnect")
        client.loop_stop.side_effect = lambda: shutdown_order.append("loop_stop")

        def start_loop():
            client.on_connect(client, None, None, SimpleNamespace(is_failure=False), None)

        client.loop_start.side_effect = start_loop
        client_factory.return_value = client
        alerts = MqttAlerts()
        alerts.configure({"mqtt_broker_host": "first-broker"})
        alerts.publish_alerts(["first"])
        alerts.configure({"mqtt_broker_host": "second-broker"})

        client.loop_stop.assert_called_once()
        client.disconnect.assert_called_once()
        self.assertEqual(shutdown_order, ["disconnect", "loop_stop"])

    def test_empty_configuration_disables_publisher(self):
        alerts = MqttAlerts()
        alerts.configure({})

        with self.assertRaisesRegex(RuntimeError, "not configured"):
            alerts.publish_alerts(["alert"])


if __name__ == "__main__":
    unittest.main()