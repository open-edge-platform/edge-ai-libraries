# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

from collections import defaultdict

import pytest

from conftest import CHUNK_DURATION_SEC, EXPECTED_CHUNKS, FRAMES_PER_CHUNK


def _frames_by_chunk(state):
    grouped = defaultdict(list)
    for frame in state.get("frames") or []:
        grouped[frame["chunkId"]].append(frame)
    return grouped


def test_summary_contract(testdata, shared_summary, summary_payload):
    """Contract checks against the single shared summary run; summary text is never compared."""
    _, state = shared_summary
    check = testdata["CHECK"]

    if check == "chunks_frames":
        chunks = state.get("chunks") or []
        assert len(chunks) == EXPECTED_CHUNKS, (
            f"Expected {EXPECTED_CHUNKS} chunks for a 60 s clip with {CHUNK_DURATION_SEC} s chunks, got {len(chunks)}"
        )
        grouped = _frames_by_chunk(state)
        assert set(grouped) == {c["chunkId"] for c in chunks}, "Frames do not map 1:1 onto the chunks"
        counts = {cid: len(frames) for cid, frames in grouped.items()}
        assert all(n == FRAMES_PER_CHUNK for n in counts.values()), (
            f"Expected {FRAMES_PER_CHUNK} frames in every chunk, got {counts}"
        )
    elif check == "audio":
        assert state.get("systemConfig", {}).get("audioModel") == summary_payload["audio"]["audioModel"]
        assert state.get("audioStatus") == "complete", f"audioStatus={state.get('audioStatus')}"
    elif check == "object_detection":
        evam = state.get("systemConfig", {}).get("evamPipeline")
        assert evam == summary_payload["evam"]["evamPipeline"], f"evamPipeline={evam!r}"
        assert state.get("inferenceConfig", {}).get("objectDetection", {}).get("model"), "No object detection model"
    elif check == "custom_prompts":
        sent = summary_payload["prompts"]
        stored = state.get("systemConfig", {})
        for key, value in sent.items():
            assert stored.get(key) == value, f"{key} not stored: {stored.get(key)!r}"
        assert (state.get("summary") or "").strip(), "Summary text is empty"
    else:
        pytest.fail(f"Unknown CHECK {check!r}")
    assert state.get("videoSummaryStatus") == "complete"


def test_search_contract(testdata, api, execution_setup, shared_search_ingest):
    status, query_id = api.search_video_embedding(execution_setup, testdata["PAYLOAD"])
    assert status == testdata["EXPECTED_RESULT"], f"Search query returned HTTP {status}"
    assert query_id, "Search response did not include a queryId"
    videos = api.wait_for_video_in_search_results(execution_setup, query_id, shared_search_ingest)
    assert shared_search_ingest in videos


def test_search_rejects_invalid_file(testdata, api, execution_setup, vss_ready):
    response = api.upload_video_response(execution_setup, testdata["FILEPATH"])
    assert response.status_code == testdata["EXPECTED_RESULT"], (
        f"Expected HTTP {testdata['EXPECTED_RESULT']} for an unsupported file, got "
        f"{response.status_code}: {response.text}"
    )


def test_summary_and_search_share_video(testdata, shared_summary, shared_search_ingest, uploaded_video, api,
                                        execution_setup):
    _, state = shared_summary
    assert state.get("videoId") == uploaded_video == shared_search_ingest
