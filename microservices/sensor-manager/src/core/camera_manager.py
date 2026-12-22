# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import logging
import threading
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit, urlunsplit

from pydantic import SecretStr

from src.core.gige import GigECameraDiscovery
from src.core.internal_types import InternalCamera, InternalNetworkCameraDetails
from src.core.onvif import NETWORK_CAMERA_ID_PREFIX, ONVIFCameraDiscovery
from src.core.usb import USBCameraDiscovery

logger = logging.getLogger("camera_manager")


class CameraNotFoundError(LookupError):
    """The requested camera is not known to the service."""


class CredentialsNotAvailableError(LookupError):
    """No credentials are stored for the camera because its ONVIF profiles were not loaded."""


def build_authenticated_rtsp_url(rtsp_url: str, username: str, password: str) -> str:
    """Return ``rtsp_url`` with percent-encoded ``username:password@`` replacing any userinfo."""
    parts = urlsplit(rtsp_url)
    host = parts.netloc.rpartition("@")[2]
    userinfo = f"{quote(username, safe='')}:{quote(password, safe='')}"
    return urlunsplit((parts.scheme, f"{userinfo}@{host}", parts.path, parts.query, parts.fragment))


class CameraManager:
    """Keeps the list of discovered USB, ONVIF and GigE cameras, including loaded ONVIF profiles.

    ONVIF credentials of cameras with loaded profiles are kept in memory only, for as long as the
    camera stays discovered, so that clients can obtain authenticated RTSP URLs.
    """

    def __init__(
        self,
        usb_discovery: USBCameraDiscovery,
        onvif_discovery: ONVIFCameraDiscovery,
        gige_discovery: GigECameraDiscovery,
    ) -> None:
        self.usb_discovery = usb_discovery
        self.onvif_discovery = onvif_discovery
        self.gige_discovery = gige_discovery
        self._usb_cameras: List[InternalCamera] = []
        self._network_cameras: List[InternalCamera] = []
        self._gige_cameras: List[InternalCamera] = []
        # camera_id -> (username, password) of cameras with loaded profiles.
        self._credentials: Dict[str, Tuple[str, SecretStr]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _update_camera_cache(
        cached_cameras: List[InternalCamera],
        discovered_cameras: List[InternalCamera],
    ) -> List[InternalCamera]:
        """Drop cameras that disappeared, add new ones and keep cached entries (with profiles)."""
        discovered = {cam.device_id: cam for cam in discovered_cameras}

        updated = []
        for cached in cached_cameras:
            if cached.device_id in discovered:
                updated.append(cached)
                del discovered[cached.device_id]
            else:
                logger.debug(f"Camera {cached.device_id} is no longer available")

        for new_cam in discovered.values():
            logger.debug(f"New camera discovered: {new_cam.device_id}")
            updated.append(new_cam)

        return updated

    def discover_usb_cameras(self) -> List[InternalCamera]:
        try:
            discovered = self.usb_discovery.discover_cameras()
            with self._lock:
                self._usb_cameras = self._update_camera_cache(self._usb_cameras, discovered)
        except Exception as e:
            logger.error(f"Failed USB camera discovery: {e}", exc_info=True)

        with self._lock:
            return self._usb_cameras.copy()

    def discover_network_cameras(self) -> List[InternalCamera]:
        try:
            discovered = self.onvif_discovery.discover_cameras()
            with self._lock:
                self._network_cameras = self._update_camera_cache(self._network_cameras, discovered)
                present = {cam.device_id for cam in self._network_cameras}
                self._credentials = {
                    camera_id: creds
                    for camera_id, creds in self._credentials.items()
                    if camera_id in present
                }
        except Exception as e:
            logger.error(f"Failed network camera discovery: {e}", exc_info=True)

        with self._lock:
            return self._network_cameras.copy()

    def discover_gige_cameras(self) -> List[InternalCamera]:
        try:
            discovered = self.gige_discovery.discover_cameras()
            with self._lock:
                # Nothing to preserve for GigE, and details (vendor, serial, capture) are filled
                # in a later sweep under the same id, so the latest sweep replaces the cache.
                self._gige_cameras = list(discovered)
        except Exception as e:
            logger.error(f"Failed GigE camera discovery: {e}", exc_info=True)

        with self._lock:
            return self._gige_cameras.copy()

    def discover_all_cameras(self) -> List[InternalCamera]:
        usb_cameras = self.discover_usb_cameras()
        network_cameras = self.discover_network_cameras()
        gige_cameras = self.discover_gige_cameras()
        logger.debug(
            f"Discovered {len(usb_cameras)} USB, {len(network_cameras)} network "
            f"and {len(gige_cameras)} GigE camera(s)"
        )
        return usb_cameras + network_cameras + gige_cameras

    def _find_cached(self, camera_id: str) -> Optional[InternalCamera]:
        with self._lock:
            for camera in self._usb_cameras + self._network_cameras + self._gige_cameras:
                if camera.device_id == camera_id:
                    return camera
        return None

    def get_camera_by_id(self, camera_id: str) -> Optional[InternalCamera]:
        """Return a camera from the cache, refreshing discovery once on a cache miss."""
        camera = self._find_cached(camera_id)
        if camera is None:
            self.discover_all_cameras()
            camera = self._find_cached(camera_id)
        return camera

    def load_camera_profiles(self, camera_id: str, username: str, password: str) -> InternalCamera:
        """Load ONVIF profiles for a discovered network camera and store them in the cache.

        On success the credentials are remembered together with the profiles; a failed attempt
        leaves the previously loaded profiles and credentials unchanged.

        Raises:
            ValueError: camera_id is not a network camera id.
            CameraNotFoundError: the camera is not currently discovered.
            CameraAuthError, CameraUnreachableError, RuntimeError: see ONVIFCameraDiscovery.
        """
        if not camera_id.startswith(NETWORK_CAMERA_ID_PREFIX):
            raise ValueError("Invalid camera type - only network cameras supported")

        if not any(c.device_id == camera_id for c in self.discover_network_cameras()):
            raise CameraNotFoundError(f"Camera with ID '{camera_id}' not found")

        camera = self.onvif_discovery.load_camera_profiles(camera_id, username, password)

        with self._lock:
            for i, cached in enumerate(self._network_cameras):
                if cached.device_id == camera_id:
                    self._network_cameras[i] = camera
                    self._credentials[camera_id] = (username, SecretStr(password))
                    break

        return camera

    def get_authenticated_rtsp_url(
        self, camera_id: str, profile_name: Optional[str] = None
    ) -> Tuple[str, str]:
        """Return ``(profile name, RTSP URL with credentials)`` of an authorized camera profile.

        The best profile is used when ``profile_name`` is not given.

        Raises:
            ValueError: camera_id is not a network camera id.
            CameraNotFoundError: the camera, the profile or its RTSP URL does not exist.
            CredentialsNotAvailableError: profiles of the camera were not loaded.
        """
        if not camera_id.startswith(NETWORK_CAMERA_ID_PREFIX):
            raise ValueError("Invalid camera type - only network cameras supported")

        self.discover_network_cameras()
        with self._lock:
            camera = next((c for c in self._network_cameras if c.device_id == camera_id), None)
            credentials = self._credentials.get(camera_id)

        if camera is None or not isinstance(camera.details, InternalNetworkCameraDetails):
            raise CameraNotFoundError(f"Camera with ID '{camera_id}' not found")
        details = camera.details
        if credentials is None or not details.profiles:
            raise CredentialsNotAvailableError(
                f"Camera with ID '{camera_id}' is not authorized - load its profiles first"
            )

        if profile_name is None:
            profile = details.best_profile
        else:
            profile = next((p for p in details.profiles if p.name == profile_name), None)
        if profile is None:
            raise CameraNotFoundError(f"Profile not found for camera with ID '{camera_id}'")
        if not profile.rtsp_url:
            raise CameraNotFoundError(f"Profile '{profile.name}' has no RTSP URL")

        username, password = credentials
        return profile.name, build_authenticated_rtsp_url(
            profile.rtsp_url, username, password.get_secret_value()
        )
