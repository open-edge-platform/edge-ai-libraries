# Configure Microservice

This document describes the configuration options available in `config.json` for the Time Series Analytics Microservice.

## Example Configuration

```json
{
  "udfs": {
    "name": "windturbine_anomaly_detector",
    "models": "windturbine_anomaly_detector.pkl",
    "device": "CPU"
  },
  "alerts": {
    "mqtt": {
      "mqtt_broker_host": "ia-mqtt-broker",
      "mqtt_broker_port": 1883,
      "name": "my_mqtt_broker",
      "mqtt_topic": "alerts/wind_turbine"
    },
    "opcua": {
      "opcua_server": "opc.tcp://ia-opcua-server:4840/freeopcua/server/",
      "namespace": 1,
      "node_id": 2004
    }
  }
}
```

> [!NOTE]
> The maximum allowed size for `config.json` is 5 KB.

## Batch Processing Window

Batch plugins (plugin names ending in `_batch`) run on a scheduled interval.
Set the `BATCH_WINDOW` environment variable in `docker/.env` to a duration such
as `20m` or `5m`; it defaults to `20m`. This setting does not affect streaming
plugins.

## Configuration Details

### **UDFs Configuration**

| Key      | Mandatory | Description                                                                                    | Example Value                        |
| -------- | --------- | ---------------------------------------------------------------------------------------------- | ------------------------------------ |
| `name`   | Yes       | The name of the UDF script.                                                                    | `"windturbine_anomaly_detector"`     |
| `models` | No        | The name of the model file used by the UDF.                                                    | `"windturbine_anomaly_detector.pkl"` |
| `device` | No        | Specifies the hardware `CPU` or `GPU` for executing the UDF model inference. Default is `CPU`. | `"CPU/cpu/GPU/gpu"`                  |

Refer to [Running inferencing on GPU](https://docs.openedgeplatform.intel.com/dev/edge-ai-suites/ai-suite-manufacturing/industrial-edge-insights-time-series/get-started.html#running-user-defined-function-udf-inference-on-gpu) for usage of GPU in Time Series - Wind Turbine Anomaly Detection Sample App.

> [!NOTE]
>
> - GPU inference for machine learning models is supported via the Intel scikit-learn extension (scikit-learn-intelex)
> - Intel iGPU (Integrated Graphics Processing Unit) drivers are included within the Time Series Analytics Microservice to facilitate GPU usage.
> - InfluxDB 3 Core runs plugins in its own Python environment. Packages installed in the API service's `/opt/tsam-venv` are not automatically available to plugins.
> - Add `scikit-learn-intelex` and any other plugin dependencies to `plugin/requirements.txt` in the uploaded plugin package. Core installs these packages when the configuration is applied.
> - Actual GPU utilization is determined by the model's compatibility with GPU execution and the available GPU hardware resources.

For plugin dependencies, use package versions supported by Core's bundled Python
runtime. Do not rely on packages installed for the API service or point Core at
`/opt/tsam-venv`.

### **Alerts Configuration** (optional)

#### **MQTT Configuration** (optional)

| Key                | Mandatory | Description                                    | Example Value      |
| ------------------ | --------- | ---------------------------------------------- | ------------------ |
| `mqtt_broker_host` | Yes       | The hostname or IP address of the MQTT broker. | `"ia-mqtt-broker"` |
| `mqtt_broker_port` | Yes       | The port number of the MQTT broker.            | `1883`             |
| `name`             | Yes       | The name of the MQTT broker configuration.     | `"my_mqtt_broker"` |
| `mqtt_topic`       | No        | Topic passed to the plugin for publishing alerts. Defaults to `alerts/wind_turbine`. | `"alerts/wind_turbine"` |

The configured plugin must use the `mqtt_topic` trigger argument to publish
alerts. The broker host and port configure the destination broker; the topic
selects the channel on that broker.

For more information on how to configure MQTT alerts, refer to [Publishing MQTT Alerts](https://docs.openedgeplatform.intel.com/dev/edge-ai-suites/ai-suite-manufacturing/industrial-edge-insights-time-series/how-to-guides/configure-alerts.html#docker-publish-mqtt-alerts)

> [!NOTE]
>
> - MQTT Broker Availability: Ensure that the MQTT broker is accessible and available on the network before initializing this client.
> - The broker must be reachable via the configured host and port.

#### **OPC UA Configuration** (optional)

| Key            | Mandatory | Description                                 | Example Value                                        |
| -------------- | --------- | ------------------------------------------- | ---------------------------------------------------- |
| `opcua_server` | Yes       | The OPC UA server endpoint URL.             | `"opc.tcp://ia-opcua-server:4840/freeopcua/server/"` |
| `namespace`    | Yes       | The namespace index for the OPC UA node.    | `1`                                                  |
| `node_id`      | Yes       | The node ID where alerts will be published. | `2004`                                               |

For more information on how to configure OPC-UA alerts, refer to [Publishing OPC-UA Alerts](https://docs.openedgeplatform.intel.com/dev/edge-ai-suites/ai-suite-manufacturing/industrial-edge-insights-time-series/how-to-guides/configure-alerts.html#docker-publish-opc-ua-alerts)

> [!NOTE]
>
> - An OPC UA server must be available and running at the specified endpoint
>   for this code to function properly.
> - Ensure the server is accessible and the connection parameters (endpoint URL, security settings, credentials)
>   are correctly configured before attempting to connect.
