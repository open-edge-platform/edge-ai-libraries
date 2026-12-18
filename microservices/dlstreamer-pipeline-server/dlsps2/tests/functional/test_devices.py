# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""GET /devices."""


def test_devices_lists_cpu(client):
    response = client.get("/devices")
    assert response.status_code == 200
    devices = response.json()
    assert devices
    for device in devices:
        assert isinstance(device["name"], str)
        assert isinstance(device["properties"], dict)
    assert "CPU" in {device["name"] for device in devices}
