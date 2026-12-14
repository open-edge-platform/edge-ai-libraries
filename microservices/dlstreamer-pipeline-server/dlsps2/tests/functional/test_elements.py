# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""GET /elements and GET /elements/{name}."""


def test_elements_lists_core_elements(client):
    response = client.get("/elements")
    assert response.status_code == 200
    elements = response.json()
    for element in elements[:10]:
        assert {"name", "plugin", "description"} <= element.keys()
    names = {element["name"] for element in elements}
    assert {"videotestsrc", "fakesink"} <= names


def test_elements_lists_dlstreamer_elements(client):
    names = {element["name"] for element in client.get("/elements").json()}
    assert {"gvadetect", "gvaclassify"} <= names


def test_element_details(client):
    response = client.get("/elements/videotestsrc")
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "videotestsrc"
    assert "videotestsrc" in body["details"]


def test_unknown_element_returns_404(client):
    assert client.get("/elements/no_such_element").status_code == 404
