# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

def test_streams_frames(testdata, api, execution_setup, vss_ready, rtsp_base):
    """Data-driven: TEST_DATA["steps"] drives /streams, /streams/batch, /search/query and /frames calls."""
    responses, _ = api.run_live_stream_steps(execution_setup, testdata, context={"rtsp_base": rtsp_base})
    final = responses[-1]
    expected = testdata.get("EXPECTED_RESULT")
    assert final.status_code == expected, (
        f"Expected final status {expected}, got {final.status_code}: {getattr(final, 'text', '')}"
    )
    expected_response = testdata.get("EXPECTED_RESPONSE")
    if expected_response:
        assert expected_response in final.text
