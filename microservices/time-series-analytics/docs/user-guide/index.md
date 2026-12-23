# Time Series Analytics

<!--hide_directive
<div class="component_card_widget">
  <a class="icon_github" href="https://github.com/open-edge-platform/edge-ai-libraries/tree/main/microservices/time-series-analytics">
     GitHub
  </a>
  <a class="icon_document" href="https://github.com/open-edge-platform/edge-ai-libraries/blob/main/microservices/time-series-analytics/README.md">
     Readme
  </a>
</div>
hide_directive-->

The Time Series Analytics microservice provides the analytics capabilities for a time series
use case.

It is a powerful, flexible solution for real-time analysis of time series data. Built on top
of **InfluxDB 3 Core**, it enables both streaming and batch processing through Core processing
triggers, seamlessly integrating with Core for efficient data storage and retrieval.

What sets this microservice apart is its support for advanced analytics through
**User-Defined Functions (UDFs)** written in Python. By leveraging the Intel® Extension for
**Scikit-learn**, you can accelerate machine learning workloads within their UDFs, unlocking
high-performance anomaly detection, predictive maintenance, and other sophisticated analytics.

The key features include:

- **Bring your own Data Sets and corresponding User Defined Functions (UDFs) for custom analytics**:
Easily implement and deploy your own Python-based analytics logic as InfluxDB 3 Core processing
plugins.
- **Seamless Integration**: Stores input data in InfluxDB 3 Core; plugins can write processed
results there when their implementation requires it.
- **Versatile Use Cases**: Ideal for anomaly detection, alerting, and advanced time series
analytics in industrial, IoT, and enterprise environments.

For more information on creating custom processing plugins, see
[Get Started](get-started.md).

<!--hide_directive
:::{toctree}
:hidden:

get-started
how-it-works
how-to-access-api
how-to-configure
api-reference
Release Notes <release-notes.md>

:::

hide_directive-->
