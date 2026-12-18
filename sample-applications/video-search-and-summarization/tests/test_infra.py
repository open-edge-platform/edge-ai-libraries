# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import pytest

pytestmark = pytest.mark.infra


def test_gateway_health(vss_ready, api, execution_setup):
    response = api.get(api.endpoint(execution_setup, "HEALTH"))
    assert response.status_code == 200, f"/manager/health returned {response.status_code}: {response.text}"
    assert response.json().get("status") == "ok"


def test_unknown_manager_route_is_404(vss_ready, api, execution_setup):
    response = api.get(execution_setup["HOST"] + "/manager/does-not-exist")
    assert response.status_code == 404, f"Expected 404 for an unknown route, got {response.status_code}"
