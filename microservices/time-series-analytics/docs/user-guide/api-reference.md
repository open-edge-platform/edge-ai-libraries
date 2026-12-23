# API Reference

**Version: 1.0.0**

## InfluxDB 3 Core API

The service provides `GET /health`, JSON ingestion through `POST /input`, native
line protocol ingestion through `POST /api/v3/write_lp`, runtime configuration
through `GET` and `POST /config`, plugin upload through `POST /plugin/package`,
and optional OPC UA and MQTT alert delivery through `POST /opcua_alerts` and
`POST /mqtt_alerts`. Processing is configured as an InfluxDB 3 Core trigger;
the removed Kapacitor pipeline endpoints are not available. MQTT alerts are
published using the broker configured under `alerts.mqtt` in `POST /config`.

`POST /mqtt_alerts` accepts a batch of messages:

```json
{
	"messages": ["Anomaly detected"]
}
```

Use the interactive API documentation at `/docs` for request schemas and
parameters.
