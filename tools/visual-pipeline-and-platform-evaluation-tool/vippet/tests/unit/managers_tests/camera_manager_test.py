# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import json
import unittest
from typing import cast

import httpx

from internal_types import (
    InternalCameraType,
    InternalGigECameraDetails,
    InternalNetworkCameraDetails,
    InternalUSBCameraDetails,
)
from managers.camera_manager import CameraManager, CameraServiceError

NET_ID = "network-camera-192.168.1.100-80"
MAIN_URL = "rtsp://192.168.1.100:554/main"

USB_CAMERA = {
    "device_id": "usb-camera-integrated-camera-0",
    "device_name": "Integrated Camera",
    "device_type": "USB",
    "details": {
        "device_path": "/dev/video0",
        "best_capture": {"fourcc": "MJPG", "width": 1920, "height": 1080, "fps": 30.0},
    },
}
NET_CAMERA = {
    "device_id": NET_ID,
    "device_name": "ONVIF Camera 192.168.1.100",
    "device_type": "NETWORK",
    "details": {
        "ip": "192.168.1.100",
        "port": 80,
        "profiles": [],
        "best_profile": None,
    },
}
MAIN_PROFILE = {
    "name": "Main",
    "rtsp_url": MAIN_URL,
    "resolution": "1920x1080",
    "encoding": "H265",
    "framerate": 30,
    "bitrate": 4096,
}
NET_CAMERA_WITH_PROFILES = {
    **NET_CAMERA,
    "details": {
        **NET_CAMERA["details"],
        "profiles": [MAIN_PROFILE],
        "best_profile": MAIN_PROFILE,
    },
}
GIGE_CAMERA = {
    "device_id": "gige-camera-basler-12345678",
    "device_name": "Basler acA1920-25gc",
    "device_type": "GIGE",
    "details": {
        "ip": "192.168.1.50",
        "vendor": "Basler",
        "model": "acA1920-25gc",
        "serial": "12345678",
        "current_capture": {
            "pixel_format": "BayerRG8",
            "width": 1920,
            "height": 1080,
            "fps": 25.0,
        },
    },
}
# Identity is unknown when the camera could not be opened during discovery.
GIGE_CAMERA_UNKNOWN = {
    "device_id": "gige-camera-aravis-fake",
    "device_name": "GigE Camera 192.168.1.51",
    "device_type": "GIGE",
    "details": {
        "ip": "192.168.1.51",
        "vendor": None,
        "model": None,
        "serial": None,
        "current_capture": None,
    },
}


class TestCameraManager(unittest.TestCase):
    """Unit tests for the sensor-manager backed CameraManager."""

    def setUp(self):
        CameraManager._instance = None
        self.requests: list[httpx.Request] = []
        self.sensors: list[dict] = [USB_CAMERA, NET_CAMERA]
        self.profiles_response = httpx.Response(
            200, json={"camera": NET_CAMERA_WITH_PROFILES}
        )
        self.rtsp_url_response = httpx.Response(
            200,
            json={
                "profile": "Main",
                "rtsp_url": "rtsp://ad%40min:p%3A%2F%40%20w@192.168.1.100:554/main",
            },
        )
        self.manager = CameraManager()
        self.manager._transport = httpx.MockTransport(self._handle)

    def tearDown(self):
        CameraManager._instance = None

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.method == "GET" and request.url.path == "/api/v1/sensors":
            return httpx.Response(200, json=self.sensors)
        if request.method == "POST" and request.url.path.endswith("/profiles"):
            return self.profiles_response
        if request.method == "GET" and request.url.path.endswith("/rtsp-url"):
            return self.rtsp_url_response
        return httpx.Response(404, json={"detail": "not found"})

    def _fail_transport(self, request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    def test_singleton(self):
        self.assertIs(CameraManager(), self.manager)

    def test_discover_all_cameras_parses_sensors(self):
        cameras = self.manager.discover_all_cameras()

        self.assertEqual(self.requests[0].url.path, "/api/v1/sensors")
        self.assertEqual(
            [c.device_type for c in cameras],
            [InternalCameraType.USB, InternalCameraType.NETWORK],
        )
        usb = cast(InternalUSBCameraDetails, cameras[0].details)
        self.assertEqual(usb.device_path, "/dev/video0")
        assert usb.best_capture is not None
        self.assertEqual(usb.best_capture.fourcc, "MJPG")
        net = cast(InternalNetworkCameraDetails, cameras[1].details)
        self.assertEqual((net.ip, net.port, net.profiles), ("192.168.1.100", 80, []))

    def test_discover_all_cameras_parses_gige_cameras(self):
        self.sensors = [USB_CAMERA, GIGE_CAMERA, GIGE_CAMERA_UNKNOWN]

        cameras = self.manager.discover_all_cameras()

        self.assertEqual(
            [c.device_type for c in cameras],
            [InternalCameraType.USB, InternalCameraType.GIGE, InternalCameraType.GIGE],
        )
        gige = cast(InternalGigECameraDetails, cameras[1].details)
        self.assertEqual(
            (gige.ip, gige.vendor, gige.model, gige.serial),
            ("192.168.1.50", "Basler", "acA1920-25gc", "12345678"),
        )
        assert gige.current_capture is not None
        self.assertEqual(gige.current_capture.pixel_format, "BayerRG8")
        self.assertEqual(
            (gige.current_capture.width, gige.current_capture.height), (1920, 1080)
        )
        self.assertEqual(gige.current_capture.fps, 25.0)
        unknown = cast(InternalGigECameraDetails, cameras[2].details)
        self.assertEqual(unknown.ip, "192.168.1.51")
        self.assertIsNone(unknown.serial)
        self.assertIsNone(unknown.current_capture)

    def test_get_gige_camera_details_by_ip(self):
        self.sensors = [GIGE_CAMERA, GIGE_CAMERA_UNKNOWN]
        self.manager.discover_all_cameras()

        known = self.manager.get_gige_camera_details_by_ip("192.168.1.50")
        unknown = self.manager.get_gige_camera_details_by_ip("192.168.1.51")

        assert known is not None
        self.assertEqual(known.serial, "12345678")
        assert unknown is not None
        self.assertIsNone(unknown.serial)
        self.assertIsNone(self.manager.get_gige_camera_details_by_ip("12345678"))
        self.assertIsNone(self.manager.get_gige_camera_details_by_ip(""))

    def test_discover_all_cameras_returns_cache_when_service_unavailable(self):
        self.manager.discover_all_cameras()
        self.manager._transport = httpx.MockTransport(self._fail_transport)

        cameras = self.manager.discover_all_cameras()

        self.assertEqual(len(cameras), 2)

    def test_discover_all_cameras_handles_invalid_payload(self):
        self.sensors = [{"device_id": "broken"}]
        self.assertEqual(self.manager.discover_all_cameras(), [])

    def test_get_camera_by_id_uses_cache_only(self):
        self.assertIsNone(self.manager.get_camera_by_id(NET_ID))
        self.manager.discover_all_cameras()
        request_count = len(self.requests)

        camera = self.manager.get_camera_by_id(NET_ID)

        assert camera is not None
        self.assertEqual(camera.device_id, NET_ID)
        self.assertEqual(len(self.requests), request_count)

    def test_get_usb_camera_details_by_device_path(self):
        self.manager.discover_all_cameras()

        details = self.manager.get_usb_camera_details_by_device_path("/dev/video0")

        assert details is not None
        assert details.best_capture is not None
        self.assertEqual(details.best_capture.fourcc, "MJPG")
        self.assertIsNone(
            self.manager.get_usb_camera_details_by_device_path("/dev/video9")
        )
        self.assertIsNone(self.manager.get_usb_camera_details_by_device_path(""))

    def test_load_camera_profiles_posts_credentials_and_caches_profiles(self):
        self.manager.discover_all_cameras()

        self.manager.load_camera_profiles(NET_ID, "admin", "secret")

        post = self.requests[-1]
        self.assertEqual(post.url.path, f"/api/v1/sensors/{NET_ID}/profiles")
        self.assertEqual(
            json.loads(post.content), {"username": "admin", "password": "secret"}
        )
        details = self.manager.get_network_camera_details_by_rtsp_url(f" {MAIN_URL} ")
        assert details is not None
        self.assertEqual(details.profiles[0].name, "Main")
        self.assertEqual(self.manager.get_encoding_for_rtsp_url(MAIN_URL), "H265")
        self.assertIsNone(self.manager.get_encoding_for_rtsp_url("rtsp://other/stream"))

    def test_get_rtsp_credentials_fetches_them_from_sensor_manager(self):
        self.sensors = [USB_CAMERA, NET_CAMERA_WITH_PROFILES]
        self.manager.discover_all_cameras()

        credentials = self.manager.get_rtsp_credentials(f" {MAIN_URL} ")

        self.assertEqual(credentials, ("ad@min", "p:/@ w"))
        request = self.requests[-1]
        self.assertEqual(request.url.path, f"/api/v1/sensors/{NET_ID}/rtsp-url")
        self.assertEqual(request.url.params["profile"], "Main")

    def test_get_rtsp_credentials_refreshes_empty_cache(self):
        self.sensors = [USB_CAMERA, NET_CAMERA_WITH_PROFILES]

        self.assertEqual(
            self.manager.get_rtsp_credentials(MAIN_URL), ("ad@min", "p:/@ w")
        )
        self.assertEqual(
            [r.url.path for r in self.requests],
            ["/api/v1/sensors", f"/api/v1/sensors/{NET_ID}/rtsp-url"],
        )

    def test_get_rtsp_credentials_unknown_url(self):
        self.sensors = [USB_CAMERA, NET_CAMERA_WITH_PROFILES]

        self.assertIsNone(self.manager.get_rtsp_credentials("rtsp://other/stream"))
        self.assertIsNone(self.manager.get_rtsp_credentials(""))
        self.assertFalse(any(r.url.path.endswith("/rtsp-url") for r in self.requests))

    def test_get_rtsp_credentials_not_authorized(self):
        self.sensors = [USB_CAMERA, NET_CAMERA_WITH_PROFILES]
        self.manager.discover_all_cameras()
        for status in (404, 409):
            self.rtsp_url_response = httpx.Response(
                status, json={"detail": "not authorized"}
            )
            with self.assertRaises(CameraServiceError) as ctx:
                self.manager.get_rtsp_credentials(MAIN_URL)
            self.assertEqual(ctx.exception.status_code, status)
            self.assertIn("authorize it again", ctx.exception.detail)

    def test_get_rtsp_credentials_service_errors(self):
        self.sensors = [USB_CAMERA, NET_CAMERA_WITH_PROFILES]
        self.manager.discover_all_cameras()

        self.rtsp_url_response = httpx.Response(200, json={"rtsp_url": None})
        with self.assertRaises(CameraServiceError) as ctx:
            self.manager.get_rtsp_credentials(MAIN_URL)
        self.assertEqual(ctx.exception.detail, "Invalid response from camera service")

        self.manager._transport = httpx.MockTransport(self._fail_transport)
        with self.assertRaises(CameraServiceError) as ctx:
            self.manager.get_rtsp_credentials(MAIN_URL)
        self.assertEqual(ctx.exception.detail, "Camera service unavailable")

    def test_load_camera_profiles_raises_service_error_with_status(self):
        for status, body, detail in [
            (
                401,
                {"detail": "Failed to load profiles - invalid credentials"},
                "invalid credentials",
            ),
            (404, {"detail": "Camera not reachable"}, "Camera not reachable"),
            (422, {"detail": [{"msg": "too long"}]}, "Invalid camera request"),
        ]:
            self.profiles_response = httpx.Response(status, json=body)
            with self.assertRaises(CameraServiceError) as ctx:
                self.manager.load_camera_profiles(NET_ID, "admin", "wrong")
            self.assertEqual(ctx.exception.status_code, status)
            self.assertIn(detail, ctx.exception.detail)
        self.assertIsNone(self.manager.get_camera_by_id(NET_ID))

    def test_load_camera_profiles_service_unavailable(self):
        self.manager._transport = httpx.MockTransport(self._fail_transport)

        with self.assertRaises(CameraServiceError) as ctx:
            self.manager.load_camera_profiles(NET_ID, "admin", "secret")

        self.assertEqual(ctx.exception.status_code, 500)
        self.assertEqual(ctx.exception.detail, "Camera service unavailable")

    def test_load_camera_profiles_escapes_camera_id(self):
        self.manager.load_camera_profiles("network-camera-a/b-80", "admin", "secret")
        self.assertEqual(
            self.requests[-1].url.raw_path,
            b"/api/v1/sensors/network-camera-a%2Fb-80/profiles",
        )


if __name__ == "__main__":
    unittest.main()
