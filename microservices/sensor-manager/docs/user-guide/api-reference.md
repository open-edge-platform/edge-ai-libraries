# API Reference

Base path: `/api/v1`. The OpenAPI schema is served at `/openapi.json` and the interactive
documentation at `/docs`.

## GET /health

Returns `{"healthy": true}` when the service is running.

## GET /sensors

Returns all USB cameras (enumerated on each request), ONVIF cameras (from the latest
WS-Discovery sweep) and GigE Vision cameras (from the latest Aravis sweep). ONVIF profiles
loaded earlier are preserved.

```json
[
  {
    "device_id": "usb-camera-integrated-camera-0",
    "device_name": "Integrated Camera",
    "device_type": "USB",
    "details": {
      "device_path": "/dev/video0",
      "best_capture": {
        "fourcc": "MJPG",
        "width": 1920,
        "height": 1080,
        "fps": 30.0
      }
    }
  },
  {
    "device_id": "network-camera-192.168.1.100-80",
    "device_name": "ONVIF Camera 192.168.1.100",
    "device_type": "NETWORK",
    "details": {
      "ip": "192.168.1.100",
      "port": 80,
      "profiles": [],
      "best_profile": null
    }
  },
  {
    "device_id": "gige-camera-basler-aca1300-30gm-21234567",
    "device_name": "Basler acA1300-30gm",
    "device_type": "GIGE",
    "details": {
      "ip": "192.168.10.20",
      "vendor": "Basler",
      "model": "acA1300-30gm",
      "serial": "21234567",
      "current_capture": {
        "pixel_format": "Mono8",
        "width": 1280,
        "height": 1024,
        "fps": 30.0
      }
    }
  }
]
```

For `GIGE` sensors, `vendor`, `model`, `serial` and `current_capture` are `null` when the camera
could not be opened (for example, because another application controls it).

| Code | Description                             |
| ---- | --------------------------------------- |
| 200  | List of sensors (possibly empty)        |
| 500  | `{"message": "..."}` – unexpected error |

## GET /sensors/{sensor_id}

Returns a single sensor. If the sensor is not cached yet, discovery is refreshed once.

| Code | Description                                                               |
| ---- | ------------------------------------------------------------------------- |
| 200  | Sensor                                                                    |
| 404  | Sensor not found                                                          |
| 422  | Invalid `sensor_id` (allowed characters: `A-Z a-z 0-9 . _ : -`, max. 256) |

## POST /sensors/{sensor_id}/profiles

Connects to an ONVIF camera and reads its media profiles. On success, the credentials are kept in
memory for as long as the camera stays discovered (see `GET /sensors/{sensor_id}/rtsp-url`). A
failed request leaves previously loaded profiles and credentials unchanged.

Request body (`username` and `password` up to 256 characters each):

```json
{ "username": "<user>", "password": "<password>" }
```

Response:

```json
{
  "camera": {
    "device_id": "network-camera-192.168.1.100-80",
    "device_name": "ONVIF Camera 192.168.1.100",
    "device_type": "NETWORK",
    "details": {
      "ip": "192.168.1.100",
      "port": 80,
      "profiles": [
        {
          "name": "MainStream",
          "rtsp_url": "rtsp://192.168.1.100:554/stream1",
          "resolution": "1920x1080",
          "encoding": "H264",
          "framerate": 30,
          "bitrate": 4096
        }
      ],
      "best_profile": {
        "name": "MainStream",
        "rtsp_url": "rtsp://192.168.1.100:554/stream1",
        "resolution": "1920x1080",
        "encoding": "H264",
        "framerate": 30,
        "bitrate": 4096
      }
    }
  }
}
```

| Code | Description                                                                   |
| ---- | ----------------------------------------------------------------------------- |
| 200  | Profiles loaded                                                               |
| 400  | `sensor_id` is not a valid network camera identifier or camera not discovered |
| 401  | Credentials rejected by the camera                                            |
| 404  | Camera not reachable                                                          |
| 422  | Invalid request body                                                          |
| 500  | Unexpected ONVIF error                                                        |

## GET /sensors/{sensor_id}/rtsp-url

Returns the RTSP URL of an ONVIF profile with the credentials stored by
`POST /sensors/{sensor_id}/profiles` embedded as percent-encoded `user:password@`. Any userinfo
reported by the camera is replaced. The optional `profile` query parameter (up to 256 characters)
selects a profile by name; the best profile is used when it is omitted.

```json
{
  "profile": "MainStream",
  "rtsp_url": "rtsp://<user>:<password>@192.168.1.100:554/stream1"
}
```

The response contains a secret and is sent with `Cache-Control: no-store`. The API has no
authentication, so do not expose the service to untrusted networks.

| Code | Description                                                         |
| ---- | ------------------------------------------------------------------- |
| 200  | Authenticated RTSP URL                                              |
| 400  | `sensor_id` is not a network camera identifier                      |
| 404  | Camera not discovered, profile not found or profile has no RTSP URL |
| 409  | Profiles (and credentials) of the camera were not loaded            |
| 422  | Invalid `sensor_id` or `profile`                                    |
| 500  | Unexpected error                                                    |
