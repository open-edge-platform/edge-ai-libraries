# Copyright (C) 2025 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

from http import HTTPStatus
from unittest.mock import MagicMock

import pytest

LIST_VIDEOS = "src.endpoints.video_management.list_videos"


def _video(video_id: str, name: str) -> dict:
    return {
        "video_id": video_id,
        "video_name": name,
        "video_path": f"{video_id}/{name}",
        "creation_ts": "2025-01-01T00:00:00",
    }


@pytest.fixture
def mock_minio(mocker):
    """Patch the storage client and referenced-media lookup used by GET /media."""
    client = MagicMock()
    client.ensure_bucket_exists.return_value = None
    client.list_all_videos.return_value = []
    mocker.patch(f"{LIST_VIDEOS}.get_minio_client", return_value=client)
    mocker.patch(f"{LIST_VIDEOS}.list_referenced_media", return_value=[])
    return client


def test_getvideos_list(test_client, mock_minio):
    """Test successful retrieval of videos list from Minio."""
    mock_minio.list_all_videos.return_value = [
        _video("video1", "file1.mp4"),
        _video("video2", "file2.mp4"),
    ]

    response = test_client.get("/media")
    assert response.status_code == HTTPStatus.OK

    response_json = response.json()
    assert response_json["status"] == "success"
    assert response_json["bucket_name"]
    assert [v["video_id"] for v in response_json["videos"]] == ["video1", "video2"]
    assert response_json["videos"][0]["video_name"] == "file1.mp4"
    assert response_json["videos"][0]["stored"] is True


def test_getvideos_includes_referenced_media(test_client, mock_minio, mocker):
    """Media ingested by reference is listed alongside stored objects."""
    mock_minio.list_all_videos.return_value = [_video("video1", "file1.mp4")]
    referenced = {
        **_video("ref1", "cam.mp4"),
        "stored": False,
        "source_path": "/ingest/cam.mp4",
    }
    mocker.patch(f"{LIST_VIDEOS}.list_referenced_media", return_value=[referenced])

    response = test_client.get("/media")
    assert response.status_code == HTTPStatus.OK

    videos = response.json()["videos"]
    assert [v["video_id"] for v in videos] == ["video1", "ref1"]
    assert videos[1]["stored"] is False
    assert videos[1]["source_path"] == "/ingest/cam.mp4"


def test_getvideos_minio_error(test_client, mock_minio):
    """Test when Minio client throws an error."""
    mock_minio.ensure_bucket_exists.side_effect = Exception("Minio error")

    response = test_client.get("/media")
    assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR


def test_getvideos_empty_bucket(test_client, mock_minio):
    """Test when bucket exists but contains no videos."""
    response = test_client.get("/media")
    assert response.status_code == HTTPStatus.OK

    response_json = response.json()
    assert response_json["status"] == "success"
    assert response_json["videos"] == []


def test_getvideos_with_bucket_param(test_client, mock_minio):
    """Test listing videos with custom bucket parameter."""
    mock_minio.list_all_videos.return_value = [_video("video1", "file1.mp4")]

    custom_bucket = "custom-bucket"
    response = test_client.get(f"/media?bucket_name={custom_bucket}")
    assert response.status_code == HTTPStatus.OK
    assert response.json()["bucket_name"] == custom_bucket

    mock_minio.ensure_bucket_exists.assert_called_once_with(custom_bucket)
    mock_minio.list_all_videos.assert_called_once_with(bucket_name=custom_bucket)
