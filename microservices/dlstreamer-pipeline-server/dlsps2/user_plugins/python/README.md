<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# DLSPS 2.0 user plugins: `mqttpublisherpy`

`mqtt_publisher.py` provides the `mqttpublisherpy` GStreamer element. It replaces
the DLSPS 1.0 `gvapython` script
[`user_scripts/gvapython/mqtt_publisher/mqtt_publisher.py`](../../../user_scripts/gvapython/mqtt_publisher/mqtt_publisher.py)
(class `MQTTPublisher`), which the DLSPS 2.0 image does not ship.

The element passes buffers through unchanged, so it can stay where the
`gvapython` element was. It publishes one MQTT message per frame, in the same
format as the script:

```json
{
  "metadata": {
    "<keys of every GVA JSON message, e.g. from gvametaconvert>": "...",
    "frame_id": 0,
    "time": 1700000000000000000,
    "img_format": "BGR"
  },
  "blob": "<base64 JPEG, or empty when publish-frame=false>"
}
```

`time` is present only with `ADD_UTCTIME_TO_METADATA=true`.

`mqttsinkpy` (in `src/core/publishers/`) is a different element. It is the sink
that DLSPS 2.0 appends for a request with
`"destination": {"metadata": {"type": "mqtt", ...}}`, modeled on the DLSPS 1.0
destinations. Do not use it as a replacement for the `gvapython` script.

## Loading

The element is a Python plugin loaded by the gst-python plugin loader
(`libgstpython.so`). The loader imports every `*.py` file in the `python/`
subdirectory of each `GST_PLUGIN_PATH` entry and registers the element named in
its `__gstelementfactory__`. The file must therefore stay in a directory called
`python`.

- **Image**: the Dockerfile copies `user_plugins/` to
  `/home/pipeline-server/user_plugins/` and appends that directory to
  `GST_PLUGIN_PATH`.
- **Development**: mount the host copy over it without rebuilding the image:
  `- "../user_plugins:/home/pipeline-server/user_plugins:ro"` in
  `docker/docker-compose.yml`.
- **Own plugins**: put them in `<dir>/python/` and add `<dir>` to
  `ADDITIONAL_GST_PLUGIN_PATH`.

Check that the element is registered:

```bash
docker exec dlsps2-pipeline-server gst-inspect-1.0 mqttpublisherpy
```

## Properties

| Property | Type | Default | Description |
|----------|------|---------|-------------|
| `topic` | string | `dlstreamer_pipeline_results` | MQTT topic |
| `publish-frame` | boolean | `false` | Add the frame to the message as a base64 JPEG |
| `qos` | int 0-2 | `0` | MQTT QoS level |
| `protocol` | int 3-5 | `4` | 3 = MQTTv31, 4 = MQTTv311, 5 = MQTTv5 |
| `tls-ca-cert` | string | empty | CA certificate path. Enables TLS when set. |
| `tls-client-cert` | string | empty | Client certificate path |
| `tls-client-key` | string | empty | Client private key path |

## Environment

| Variable | Description |
|----------|-------------|
| `MQTT_HOST` | Broker hostname or IP address. Required. |
| `MQTT_PORT` | Broker port. Default `1883`. |
| `ADD_UTCTIME_TO_METADATA` | `true` adds `metadata.time` (UTC, ns) unless a GVA message already set `time`. |

## Migrating from the gvapython script

### Pipeline string

Replace the `gvapython` element and turn the `kwarg` keys into properties:

```text
# DLSPS 1.0
... ! gvametaconvert name=metaconvert ! gvapython class=MQTTPublisher function=process module=/home/pipeline-server/gvapython/mqtt_publisher/mqtt_publisher.py name=mqtt_publisher kwarg={"topic":"{parameters[mqtt_topic]}","publish_frame":true} ! ...

# DLSPS 2.0
... ! gvametaconvert name=metaconvert ! mqttpublisherpy name=mqtt_publisher topic={parameters[mqtt_topic]} publish-frame=true ! ...
```

| `kwarg` key (1.0) | Property (2.0) |
|-------------------|----------------|
| `topic` | `topic` |
| `publish_frame` | `publish-frame` |
| `qos` | `qos` |
| `protocol` | `protocol` |
| `tls.ca_cert` | `tls-ca-cert` |
| `tls.client_cert` | `tls-client-cert` |
| `tls.client_key` | `tls-client-key` |

### `config.json` parameters

A 1.0 pipeline passed request parameters to the script as one JSON `kwarg`.
Remove `property` and `format` so that each key of the request object is set as
a property of the element (the default `element-properties` format):

```jsonc
// DLSPS 1.0
"mqtt_publisher": {"element": {"name": "mqtt_publisher", "property": "kwarg", "format": "json"}, "type": "object"}

// DLSPS 2.0
"mqtt_publisher": {"element": {"name": "mqtt_publisher"}, "type": "object"}
```

Requests such as `"parameters": {"mqtt_publisher": {"publish_frame": true, "topic": "t"}}`
keep working, because GStreamer accepts `_` in place of `-` in property names.
A nested `tls` object does not map to a property: send `tls-ca-cert`,
`tls-client-cert` and `tls-client-key` instead.

### Behavior changes

- `MQTT_PORT` is optional (default `1883`); 1.0 required it.
- A missing or invalid `MQTT_HOST` or `MQTT_PORT`, or a TLS setup failure,
  fails the pipeline start with an error on the bus.
- While the broker is not connected, messages are dropped and the error is
  logged once, not once per frame. Buffers still flow downstream.
- Frames are JPEG-encoded (quality 85) with row padding taken into account.
  Supported raw formats: `BGR`, `RGB`, `BGRA`, `BGRx`, `RGBA`, `RGBx`, `GRAY8`,
  `NV12`, `I420`. Other raw formats publish an empty `blob` and log a warning.
  Non-raw buffers (for example `image/jpeg`) are sent as they are.
- The client disconnects from the broker when the pipeline stops.

## Tests

`tests/unit/test_mqtt_publisher.py`, run with `make test` from `dlsps2/`.
