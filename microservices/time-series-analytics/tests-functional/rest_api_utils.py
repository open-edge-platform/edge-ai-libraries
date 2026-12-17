#
# Apache v2 license
# Copyright (C) 2025 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#

import pytest
import requests
import time
import json
import os
import copy
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from common_utils import assert_condition, exec_command

# Read the config.json file
TS_DIR = os.path.join(os.getcwd(), "..")
INFLUXDB3_CONTAINER = "ia-time-series-analytics-microservice"
INFLUXDB3_PORT = 8181
with open(os.path.join(TS_DIR, "config.json")) as f:
    config_file = json.load(f)
print(config_file)

def run_command(command):
    """Run a shell-free command and return the output."""
    result = exec_command(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"Command failed: {command}\n{result.stderr}")
    return result

def influxdb3_auth_headers():
    token_file = run_command([
        "docker", "exec", INFLUXDB3_CONTAINER, "cat", "/run/secrets/admin-token"
    ])
    return {"Authorization": f"Bearer {json.loads(token_file.stdout)['token']}"}


def check_core_trigger_ready():
    trigger_name = config_file["plugin"]["name"]
    response = requests.get(
        f"http://localhost:{INFLUXDB3_PORT}/api/v3/query_sql",
        params={
            "db": "datain",
            "q": (
                "SELECT trigger_name, disabled FROM system.processing_engine_triggers "
                f"WHERE trigger_name = '{trigger_name}'"
            ),
            "format": "json",
        },
        headers=influxdb3_auth_headers(),
        timeout=10,
    )
    return response.status_code == 200 and any(
        trigger["trigger_name"] == trigger_name and not trigger["disabled"]
        for trigger in response.json()
    )


def wait_for_service(port, timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            response = requests.get(f"http://localhost:{port}/health", timeout=3)
            if response.status_code == 200:
                return
        except requests.RequestException:
            pass
        time.sleep(2)
    raise TimeoutError(f"Time Series Analytics API did not become ready within {timeout} seconds")


def wait_for_core_trigger_ready(timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if check_core_trigger_ready():
                return
        except (requests.RequestException, RuntimeError, ValueError):
            pass
        time.sleep(2)
    raise TimeoutError(f"InfluxDB 3 trigger did not become ready within {timeout} seconds")

## REST API Tests 

# Get health check /health endpoint
def health_check(port):
    """
    Test the health check endpoint of the Time Series Analytics service.
    """
    url = f"http://localhost:{port}/health"
    try:
        response = requests.get(url, timeout=10)
        assert_condition(response.status_code == 200)
        assert_condition(response.json() == {"status": "InfluxDB 3 Core is running"})
    except Exception as e:
        pytest.fail(f"Health check failed: {e}")

# Post the OPC UA alerts /opcua_alerts endpoint
def opcua_alerts(port):
    """
    Test the OPC UA alerts endpoint of the Time Series Analytics service.
    """
    alert_message = {"message": "Test alert"}
    try:
        url = f"http://localhost:{port}/opcua_alerts"
        response = requests.post(url, json=alert_message, timeout=10)
        assert_condition(response.status_code == 400)
        assert_condition(response.json() == {'detail': 'OPC UA alerts are not configured in the service'})
    except Exception as e:
        pytest.fail(f"Failed to post OPC UA alerts: {e}")

# Post valid input data to the /input endpoint
def input_endpoint(port):
    """
    Test the input endpoint of the Time Series Analytics service.
    """
    input_data = {
        "topic": "point_data",
        "tags": {
        },
        "fields": {
            "temperature": 30
        },
        "timestamp": 0
    }
    try:
        url = f"http://localhost:{port}/input"
        response = requests.post(
            url, json=input_data, timeout=10
        )
        assert_condition(response.status_code == 200)
        assert_condition(response.json() == {"status": "success", "message": "Data sent to Time Series Analytics microservice"})
    except Exception as e:
        pytest.fail(f"Failed to post valid input data: {e}")

# Post invalid input data to the /input endpoint
def input_endpoint_invalid_data(port):
    """
    Test the input endpoint of the Time Series Analytics service.
    """
    input_data = {
        "topic": "point_data",
        "tags": {
        },
        "fields": {
            "temperature": "invalid_value"  # Invalid temperature value
        },
        "timestamp": 0
    }
    try:
        url = f"http://localhost:{port}/input"
        response = requests.post(url, json=input_data, timeout=10)
        assert_condition(response.status_code == 400)
        assert_condition("unable to parse 'point_data temperature=invalid_value" in response.json().get("detail", ""))
    except Exception as e:
        pytest.fail(f"Failed to post invalid input data: {e}")
    input_data["fields"]["temperature"] = ""
    try:
        url = f"http://localhost:{port}/input"
        response = requests.post(url, json=input_data, timeout=10)
        assert_condition(response.status_code == 400)
        assert_condition("missing field value" in response.json().get("detail", ""))
    except Exception as e:
        pytest.fail(f"Failed to post no input data: {e}")

# Get config data from the /config endpoint
def get_config_endpoint(port):
    """
    Test the config endpoint of the Time Series Analytics service.
    """
    url = f"http://localhost:{port}/config"
    try:
        response = requests.get(url, timeout=10)
        assert_condition(response.status_code == 200)
        print("get config =", response.json())
        assert_condition(response.json() == config_file)
    except Exception as e:
        pytest.fail(f"Failed to get config data: {e}")

# Upload the Core plugin package to the package endpoint
def upload_tar_file(port):
    """
    Create and upload the temperature plugin tar to the microservice.
    Equivalent to:
        tar cf temperature_classifier.tar plugin/
        curl -X POST http://localhost:<port>/plugin/package -F "file=@temperature_classifier.tar"
    """
    tar_path = os.path.join(TS_DIR, "temperature_classifier.tar")
    prev_dir = os.getcwd()
    try:
        os.chdir(TS_DIR)
        run_command(["tar", "--exclude=__pycache__", "--exclude=*.pyc", "-cf", tar_path, "plugin/"])
    except RuntimeError as e:
        pytest.fail(f"Failed to create tar file: {e}")
    finally:
        os.chdir(prev_dir)

    url = f"http://localhost:{port}/plugin/package"
    try:
        with open(tar_path, "rb") as tf:
            response = requests.post(url, files={"file": ("temperature_classifier.tar", tf, "application/x-tar")}, timeout=30)
        assert_condition(response.status_code == 200)
        assert_condition(response.json().get("status") == "success")
    except Exception as e:
        pytest.fail(f"Failed to upload tar file: {e}")

# Post config.json to the /config endpoint
def update_config(port):
    """
    Post config.json to the microservice to activate the uploaded plugin.
    Equivalent to:
        curl -s -X POST http://localhost:<port>/config
            -H 'accept: application/json'
            -H 'Content-Type: application/json'
            -d @config.json
    """
    url = f"http://localhost:{port}/config"
    try:
        headers = {"accept": "application/json", "Content-Type": "application/json"}
        response = requests.post(url, json=config_file, headers=headers, timeout=10)
        assert_condition(response.status_code == 200)
        assert_condition(response.json() == {"status": "success", "message": "Configuration updated successfully"})
    except Exception as e:
        pytest.fail(f"Failed to update config: {e}")

# Post config data to the /config endpoint
def post_config_endpoint(port, command):
    """
    Test the config endpoint of the Time Series Analytics service.
    """
    url = f"http://localhost:{port}/config"
    try:
        response = requests.post(url, json=config_file, timeout=10)
        assert_condition(response.status_code == 200)
        assert_condition(response.json() == {"status": "success", "message": "Configuration updated successfully"})
        applied_config = requests.get(url, timeout=10)
        assert_condition(applied_config.status_code == 200)
        assert_condition(applied_config.json() == config_file)
    except Exception as e:
        pytest.fail(f"Failed to post config data: {e}")

# Test concurrent API requests
def concurrent_api_requests(port):
    """
    Test concurrent API requests to the Time Series Analytics service.
    """
    url = f"http://localhost:{port}"
    input_data = {
        "topic": "point_data",
        "tags": {},
        "fields": {"temperature": 30},
        "timestamp": 0
    }
    config_file_alerts = copy.deepcopy(config_file)
    config_file_alerts["alerts"] = {}
    opcua_alert = {"message": "Test alert"}
    endpoints = ['/health', '/config', '/opcua_alerts', '/input' ]
    print("config file alert", config_file_alerts)
    print("config file", config_file)
    def get_request(endpoint):
        try:
            response = requests.get(url + endpoint, timeout=10)
            return response.status_code, response.text
        except Exception as e:
            return None, str(e)
    
    def post_request(endpoint, data):
        try:
            response = requests.post(url + endpoint, json=data, timeout=10)
            return response.status_code, response.json()
        except Exception as e:
            return None, str(e)

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=5) as executor:
        try:
            future_get_health = executor.submit(get_request, endpoints[0])
            future_get_config = executor.submit(get_request, endpoints[1])
            
            # Schedule the POST request
            future_post_alert = executor.submit(post_request, endpoints[2], opcua_alert)
            future_post_input = executor.submit(
                post_request, endpoints[3], input_data
            )
            future_post_config = executor.submit(post_request, endpoints[1], config_file)

            # Retrieve results
            get_health_result = future_get_health.result()
            get_config_result = future_get_config.result()
            post_alert_result = future_post_alert.result()

            print(f"GET /health: {get_health_result}")
            print(f"GET /config: {get_config_result}")
            print(f"POST /opcua_alerts: {post_alert_result}")
            print(f"POST /input: {future_post_input.result()}")
            print(f"POST /config: {future_post_config.result()}")

            health_status_code = [200, 503]
            health_status_json = [{"status": "InfluxDB 3 Core is running"}, {"status": "InfluxDB 3 Core is not running"}]
            assert_condition(get_health_result[0] in health_status_code)
            assert_condition(json.loads(get_health_result[1]) in health_status_json)
            assert_condition(get_config_result[0] == 200)
            assert_condition(
                json.loads(get_config_result[1]) == config_file
                or json.loads(get_config_result[1]) == config_file_alerts
            )
            assert_condition(post_alert_result[0] == 400)
            assert_condition(post_alert_result[1] == {'detail': 'OPC UA alerts are not configured in the service'})
            assert_condition(future_post_input.result()[0] in (200, 503))
            assert_condition(
                future_post_input.result()[1] == {"status": "success", "message": "Data sent to Time Series Analytics microservice"}
                or future_post_input.result()[1] == {"detail": "InfluxDB 3 Core is not running"}
                or future_post_input.result()[1] == {"detail": "InfluxDB 3 processing plugin is not ready"}
            )
            assert_condition(future_post_config.result()[0] == 200)
            assert_condition(future_post_config.result()[1] == {"status": "success", "message": "Configuration updated successfully"})
        except Exception as e:
            pytest.fail(f"Concurrent API requests failed: {e}")

# Post invalid config data to the /config endpoint
def post_invalid_config_endpoint(port, command):
    """
    Test the config endpoint of the Time Series Analytics service.
    """
    url = f"http://localhost:{port}/config"
    invalid_config_data = copy.deepcopy(config_file)
    invalid_config_data["plugin"]["name"] = "plugin_classifier"
    try:
        response = requests.post(url, json=invalid_config_data, timeout=10)
        assert_condition(response.status_code == 422)
        response_json = response.json()
        assert_condition("Plugin package validation failed" in response_json.get("detail", ""))
        applied_config = requests.get(url, timeout=10)
        assert_condition(applied_config.status_code == 200)
        assert_condition(applied_config.json() == config_file)
    except Exception as e:
        pytest.fail(f"Failed to post config data: {e}")
