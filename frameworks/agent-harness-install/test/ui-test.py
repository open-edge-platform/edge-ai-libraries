#!/usr/bin/env python3
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Offline tests for scripts/ui/server.py (profile building, security checks, runs).

Run: python3 test/ui-test.py -v
"""

import base64
import http.client
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
import io

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "ui"))
import server  # noqa: E402


def bash_works():
    exe = shutil.which("bash")
    if not exe:
        return False
    try:
        return subprocess.run([exe, "-c", "true"], timeout=20, check=False).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


HAVE_BASH = bash_works()


class Client:
    """Tiny cookie-aware client for the loopback server."""

    def __init__(self, port):
        self.port = port
        self.cookie = None

    def request(self, method, path, body=None, headers=None, json_body=True):
        merged = {}
        if self.cookie:
            merged["Cookie"] = self.cookie
        if method == "POST":
            merged["Origin"] = "http://127.0.0.1:%d" % self.port
            if json_body:
                merged["Content-Type"] = "application/json"
        merged.update(headers or {})
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        payload = None if body is None else (json.dumps(body) if json_body else body)
        conn.request(method, path, body=payload, headers=merged)
        response = conn.getresponse()
        data = response.read()
        result = (response.status, dict(response.getheaders()), data)
        conn.close()
        return result

    def json(self, method, path, body=None, **kwargs):
        status, headers, data = self.request(method, path, body, **kwargs)
        return status, json.loads(data.decode() or "{}")


class ServerTestCase(unittest.TestCase):
    def setUp(self):
        self.app = server.AppState()
        self.httpd = server.Server(("127.0.0.1", 0), self.app)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.client = Client(self.port)

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.app.cleanup()

    def login(self):
        status, headers, _ = self.client.request("GET", "/?token=" + self.app.token)
        self.assertEqual(status, 303)
        self.client.cookie = headers["Set-Cookie"].split(";")[0]


class SchemaTests(unittest.TestCase):
    def test_schema_matches_the_installer_allowlist(self):
        keys, flags = server.load_config_keys()
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(set(keys), set(server.FIELD_BY_KEY))
        self.assertEqual(flags, server.FLAG_KEYS)
        self.assertEqual(flags, {f["key"] for f in server.FIELDS if f["kind"] == "flag"})

    def test_the_key_file_is_read_with_crlf_and_comments_and_refuses_junk(self):
        path = os.path.join(tempfile.mkdtemp(prefix="ahi-ui-keys-"), "config-keys")
        self.addCleanup(shutil.rmtree, os.path.dirname(path), ignore_errors=True)
        with open(path, "wb") as handle:
            handle.write(b"# comment\r\n\r\nHARNESS_A\r\n  # indented comment\r\nSKIP_B flag\r\n")
        self.assertEqual(server.load_config_keys(path), (["HARNESS_A", "SKIP_B"], {"SKIP_B"}))
        for junk in (b"A B\n", b"A flag extra\n"):
            with open(path, "wb") as handle:
                handle.write(junk)
            with self.assertRaises(ValueError):
                server.load_config_keys(path)

    def test_choice_labels_name_real_choices(self):
        for field in server.FIELDS:
            self.assertLessEqual(set(field["choice_labels"]), set(field["choices"]), field["key"])

    def test_openshell_is_presented_as_security(self):
        runtime = server.FIELD_BY_KEY["HARNESS_RUNTIME"]
        self.assertEqual(runtime["label"], "Agent isolation")
        self.assertEqual(runtime["choices"], ["host", "openshell"])
        self.assertEqual(runtime["choice_labels"], {"host": "Run on the host", "openshell": "OpenShell sandbox"})
        gateway = server.FIELD_BY_KEY["HARNESS_OPENSHELL_GATEWAY"]
        self.assertEqual(gateway["group"], "security")
        groups = {g["id"]: g for g in server.schema_payload()["groups"]}
        self.assertFalse(groups["security"]["essential"])

    def test_every_select_default_is_a_choice(self):
        for field in server.FIELDS:
            if field["kind"] == "select" and field["default"]:
                self.assertIn(field["default"], field["choices"], field["key"])

    def test_schema_defaults_match_the_installer(self):
        pattern = re.compile(r'^\s*(\w+)="\$\{\1:-([^}"]*)\}"\s*$', re.M)
        found = {}
        lib = os.path.join(ROOT, "scripts", "lib")
        for name in sorted(os.listdir(lib)):
            if name.endswith(".sh"):
                with open(os.path.join(lib, name), encoding="utf-8") as handle:
                    for key, value in pattern.findall(handle.read()):
                        found.setdefault(key, []).append(value.replace("$HOME", server.HOME))
        checked = 0
        for field in server.FIELDS:
            if field["kind"] in ("select", "flag") or field["key"] not in found:
                continue
            checked += 1
            self.assertIn(field["default"], found[field["key"]], field["key"])
        self.assertGreater(checked, 15)

    def test_only_the_three_essentials_are_always_shown(self):
        schema = server.schema_payload()
        essential = [g["id"] for g in schema["groups"] if g["essential"]]
        self.assertEqual(essential, [server.ESSENTIALS_GROUP])
        shown = [f["key"] for f in schema["fields"] if f["group"] == server.ESSENTIALS_GROUP]
        self.assertEqual(shown, ["HARNESS_AGENT", "HARNESS_RUNTIME", "HARNESS_HF_MODEL"])
        self.assertTrue(all(f["show_if"] is None for f in schema["fields"] if f["key"] in shown))
        self.assertTrue({f["group"] for f in schema["fields"]} <= {g["id"] for g in schema["groups"]})

    def test_show_if_rules_name_real_fields_and_values(self):
        def leaves(rule):
            for sub in rule.get("all", []) + rule.get("any", []):
                yield from leaves(sub)
            if "key" in rule:
                yield rule

        conditional = [f for f in server.FIELDS if f["show_if"]]
        self.assertGreaterEqual(len(conditional), 10)
        for field in conditional:
            for leaf in leaves(field["show_if"]):
                target = server.FIELD_BY_KEY[leaf["key"]]
                self.assertNotEqual(leaf["key"], field["key"])
                self.assertEqual(sum(name in leaf for name in ("value", "not", "set")), 1, field["key"])
                for name in ("value", "not"):
                    if name in leaf and target["kind"] == "select":
                        self.assertIn(leaf[name], target["choices"], field["key"])


class TunnelHintTests(unittest.TestCase):
    def test_tunnel_command_uses_the_address_the_client_connected_to(self):
        saved = os.environ.get("SSH_CONNECTION")
        os.environ["SSH_CONNECTION"] = "10.1.1.5 50000 10.49.88.89 22"
        try:
            self.assertRegex(server.tunnel_command(8765), r"^ssh -N -L 8765:127\.0\.0\.1:8765 \S+@10\.49\.88\.89$")
        finally:
            if saved is None:
                del os.environ["SSH_CONNECTION"]
            else:
                os.environ["SSH_CONNECTION"] = saved


class SudoStepsTests(unittest.TestCase):
    def setUp(self):
        self.saved = (server._probe, shutil.which, dict(os.environ), server._docker_group_stale)
        server._docker_group_stale = lambda: False
        for key in ("SKIP_BASE", "SKIP_DOCKER", "SKIP_PYTHON"):
            os.environ.pop(key, None)

    def tearDown(self):
        server._probe, shutil.which, _, server._docker_group_stale = self.saved
        os.environ.clear()
        os.environ.update(self.saved[2])

    def test_nothing_missing_needs_no_sudo(self):
        server._probe = lambda argv, timeout=20: True
        shutil.which = lambda name: "/usr/bin/" + name
        steps = server.sudo_steps()
        self.assertNotIn("SKIP_DOCKER", steps)
        self.assertNotIn("SKIP_PYTHON", steps)

    def test_missing_docker_and_python_are_reported_and_env_skip_wins(self):
        server._probe = lambda argv, timeout=20: False
        shutil.which = lambda name: "/usr/bin/" + name
        self.assertTrue({"SKIP_DOCKER", "SKIP_PYTHON"} <= set(server.sudo_steps()))
        os.environ["SKIP_DOCKER"] = "1"
        self.assertNotIn("SKIP_DOCKER", server.sudo_steps())
        os.environ["SKIP_DOCKER"] = "0"
        self.assertNotIn("SKIP_DOCKER", server.sudo_steps())

    def test_the_python_check_is_one_import_and_creates_no_venv(self):
        seen = []
        server._probe = lambda argv, timeout=20: seen.append(argv) or True
        shutil.which = lambda name: "/usr/bin/" + name
        server.sudo_steps()
        self.assertIn(["python3", "-c", "import venv, ensurepip, yaml"], seen)
        self.assertFalse([argv for argv in seen if "-m" in argv])

    def test_repeated_preflights_reuse_the_probe_until_a_run_finishes(self):
        calls = []
        saved = server.sudo_steps
        self.addCleanup(lambda: setattr(server, "sudo_steps", saved) or server.sudo_steps_forget())
        server.sudo_steps = lambda: calls.append(1) or {"SKIP_DOCKER": "x"}
        server.sudo_steps_forget()
        self.assertEqual(server.sudo_steps_cached(), {"SKIP_DOCKER": "x"})
        server.sudo_steps_cached()
        self.assertEqual(len(calls), 1)
        server.sudo_steps_forget()
        server.sudo_steps_cached()
        self.assertEqual(len(calls), 2)

    def test_docker_group_member_with_a_stale_shell_needs_no_sudo(self):
        server._probe = lambda argv, timeout=20: argv[0] != "docker"
        shutil.which = lambda name: "/usr/bin/" + name
        self.assertIn("SKIP_DOCKER", server.sudo_steps())
        server._docker_group_stale = lambda: True
        self.assertNotIn("SKIP_DOCKER", server.sudo_steps())


class HardwareTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="ahi-ui-hw-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def put(self, path, text=""):
        full = self.root + path
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)

    def test_cpu_model_is_cleaned_up_and_nothing_else_is_found_on_a_bare_machine(self):
        self.put("/proc/cpuinfo", "processor\t: 0\nmodel name\t: Intel(R) Core(TM)  Ultra 7 265H\n")
        self.assertEqual(server.hardware(self.root), {"cpu": "Intel Core Ultra 7 265H", "gpus": 0, "npus": 0, "detectable": True})

    def test_only_intel_nodes_that_exist_in_dev_count(self):
        self.put("/sys/class/drm/renderD128/device/vendor", "0x8086\n")
        self.put("/dev/dri/renderD128")
        self.put("/sys/class/drm/renderD129/device/vendor", "0x10de\n")
        self.put("/dev/dri/renderD129")
        self.put("/sys/class/drm/renderD130/device/vendor", "0x8086\n")
        self.put("/sys/class/accel/accel0/device/vendor", "0x8086\n")
        self.put("/dev/accel/accel0")
        found = server.hardware(self.root)
        self.assertEqual((found["gpus"], found["npus"]), (1, 1))

    def test_the_preflight_reports_the_hardware(self):
        saved = (server.sudo_steps, server.deployment_state, shutil.which)
        self.addCleanup(lambda: setattr(server, "sudo_steps", saved[0]) or setattr(server, "deployment_state", saved[1]) or setattr(shutil, "which", saved[2]))
        server.sudo_steps = lambda: {}
        server.deployment_state = lambda *args: {}
        shutil.which = lambda name: None
        self.assertEqual(set(server.preflight()["hardware"]), {"cpu", "gpus", "npus", "detectable"})


class DeploymentStateTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="ahi-ui-home-")
        self.saved = (os.path.expanduser, os.environ.get("HARNESS_STATE_DIRNAME"))
        os.path.expanduser = lambda path: self.home
        os.environ["HARNESS_STATE_DIRNAME"] = ".ahi-state"
        self.root = os.path.join(self.home, ".ahi-state")

    def tearDown(self):
        os.path.expanduser = self.saved[0]
        if self.saved[1] is None:
            os.environ.pop("HARNESS_STATE_DIRNAME", None)
        else:
            os.environ["HARNESS_STATE_DIRNAME"] = self.saved[1]
        shutil.rmtree(self.home, ignore_errors=True)

    def touch(self, *parts, text=""):
        path = os.path.join(self.root, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def test_reports_what_is_installed(self):
        self.assertEqual(server.deployment_state(), {"agent": None, "host_agents": [], "openshell_agents": [], "inference": False})
        self.touch("models", "config.json")
        self.assertEqual(server.deployment_state()["agent"], None)
        self.touch("ovms-managed", text="1")
        self.assertTrue(server.deployment_state()["inference"])
        self.touch("installed-agent", text="hermes\n")
        self.assertEqual(server.deployment_state()["agent"], "hermes")
        self.touch("openshell", "openclaw", "profile.json", text="{}")
        self.assertEqual(server.deployment_state()["openshell_agents"], [])
        self.touch("openshell", "openclaw", "provider.json", text="{}")
        self.assertEqual(server.deployment_state()["openshell_agents"], ["openclaw"])

    def test_a_sandbox_that_was_never_created_is_not_installed(self):
        self.touch("openshell", "hermes", "profile.json", text="{}")
        self.touch("openshell", "hermes", "provider.json", text="{}")
        self.assertEqual(server.deployment_state()["openshell_agents"], ["hermes"])
        # The installer leaves this marker from just before sandbox creation until it succeeded.
        self.touch("openshell", "hermes", "sandbox-pending", text="ahi-x")
        self.assertEqual(server.deployment_state()["openshell_agents"], [])
        os.remove(os.path.join(self.root, "openshell", "hermes", "sandbox-pending"))
        self.assertEqual(server.deployment_state()["openshell_agents"], ["hermes"])

    def test_the_form_directory_is_used_unless_the_environment_sets_one(self):
        os.makedirs(os.path.join(self.home, "form-state"))
        with open(os.path.join(self.home, "form-state", "installed-agent"), "w", encoding="utf-8") as handle:
            handle.write("openclaw")
        self.assertIsNone(server.deployment_state("form-state")["agent"])
        del os.environ["HARNESS_STATE_DIRNAME"]
        self.assertEqual(server.deployment_state("form-state")["agent"], "openclaw")
        self.assertIsNone(server.deployment_state("../form-state")["agent"])

    def test_an_unreadable_marker_does_not_break_the_report(self):
        os.makedirs(self.root)
        with open(os.path.join(self.root, "installed-agent"), "wb") as handle:
            handle.write(b"\xff\xfe\x00")
        self.touch("ovms-managed", text="0\n")
        self.assertEqual(server.deployment_state(), {"agent": None, "host_agents": [], "openshell_agents": [], "inference": False})

    def test_every_recorded_host_agent_is_reported_and_a_cli_alone_is_not(self):
        self.touch("installed-agent", text="hermes\n")
        for cli in ("openclaw", "dcode"):
            path = os.path.join(self.home, ".local", "bin", cli)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("#!/bin/sh\n")
            os.chmod(path, 0o755 if os.name != "nt" else 0o666)
        state = server.deployment_state()
        self.assertEqual((state["agent"], state["host_agents"]), ("hermes", ["hermes"]))
        self.touch("host-agents", text="openclaw\r\ndeepagents-code\n../evil\nnot-an-agent\n")
        self.assertEqual(server.deployment_state()["host_agents"], ["deepagents-code", "hermes", "openclaw"])
        os.remove(os.path.join(self.root, "installed-agent"))
        os.remove(os.path.join(self.root, "host-agents"))
        self.assertEqual(server.deployment_state()["host_agents"], [])

    def test_an_unknown_recorded_agent_is_ignored(self):
        self.touch("installed-agent", text="../evil")
        self.assertIsNone(server.deployment_state()["agent"])


class RunResultTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="ahi-ui-home-")
        self.saved_env = dict(os.environ)
        for key in [k for k in os.environ if k.startswith("HARNESS_")]:
            del os.environ[key]
        self.saved_expanduser = os.path.expanduser
        os.path.expanduser = lambda path: self.home

    def tearDown(self):
        os.path.expanduser = self.saved_expanduser
        os.environ.clear()
        os.environ.update(self.saved_env)
        shutil.rmtree(self.home, ignore_errors=True)

    def result(self, values, action="install", status="succeeded", lines=()):
        return server.run_result(action, status, values, list(lines))

    def test_a_host_install_lists_the_endpoints(self):
        result = self.result({"HARNESS_AGENT": "hermes", "HARNESS_HF_MODEL": "org/m"})
        self.assertEqual((result["outcome"], result["agent"], result["runtime"], result["model"]), ("succeeded", "hermes", "host", "org/m"))
        self.assertEqual(
            [(e["label"], e["url"]) for e in result["endpoints"]],
            [("Inference Router", "http://127.0.0.1:8010/v1"), ("OpenVINO Model Server", "http://127.0.0.1:8000/v3")],
        )
        self.assertNotIn("next", result)

    def test_endpoints_follow_the_settings_and_the_environment_wins(self):
        values = {"HARNESS_IR_PORT": "9010", "HARNESS_ADVERTISED_HOST": "10.1.2.3", "HARNESS_LLM_ROUTER_ENDPOINT": "http://up:1/v1"}
        urls = {e["label"]: e["url"] for e in self.result(values)["endpoints"]}
        self.assertEqual(urls, {"Inference Router": "http://10.1.2.3:9010/v1"})
        os.environ["HARNESS_IR_PORT"] = "9999"
        self.assertEqual(self.result(values)["endpoints"][0]["url"], "http://10.1.2.3:9999/v1")

    def test_the_host_saved_by_an_earlier_install_is_used_unless_one_is_set(self):
        root = os.path.join(self.home, ".agent-harness-install")
        os.makedirs(root)
        with open(os.path.join(root, "advertised-host"), "w", encoding="utf-8") as handle:
            handle.write("192.168.1.5\n")
        self.assertEqual(self.result({})["endpoints"][0]["url"], "http://192.168.1.5:8010/v1")
        self.assertEqual(self.result({"HARNESS_ADVERTISED_HOST": "127.0.0.1"})["endpoints"][0]["url"], "http://127.0.0.1:8010/v1")

    def test_a_jaeger_ui_link_appears_only_for_the_managed_jaeger_backend(self):
        values = {"HARNESS_OBS_ENABLE": "1", "HARNESS_OBS_BACKEND": "jaeger", "HARNESS_JAEGER_UI_PORT": "17000"}
        links = [e for e in self.result(values)["endpoints"] if e.get("link")]
        self.assertEqual([(e["label"], e["url"]) for e in links], [("Jaeger UI", "http://127.0.0.1:17000")])
        for other in ({}, {**values, "HARNESS_OBS_BACKEND": "sqlite"}, {**values, "HARNESS_OBS_ENDPOINT": "http://j:4318"}):
            self.assertFalse([e for e in self.result(other)["endpoints"] if e.get("link")], other)

    def test_an_ipv6_host_is_bracketed_in_urls_unless_it_already_is(self):
        for host, shown in (("fe80::1", "[fe80::1]"), ("[fe80::1]", "[fe80::1]")):
            urls = [e["url"] for e in self.result({"HARNESS_ADVERTISED_HOST": host})["endpoints"]]
            self.assertEqual(urls, ["http://%s:8010/v1" % shown, "http://%s:8000/v3" % shown])

    def test_a_status_check_belongs_to_the_install_it_looks_at(self):
        app = server.AppState()
        self.addCleanup(shutil.rmtree, app.tmpdir, ignore_errors=True)

        def finish(action, values, status="succeeded"):
            run = server.Run(str(len(app.runs) + 1), action, [], values=values)
            run.status = status
            app.runs[run.id] = run
            return run

        mine = {"HARNESS_AGENT": "hermes", "HARNESS_HF_MODEL": "org/m"}
        self.assertIsNone(app.last_deployment())
        finish("install", mine)
        previous = app.last_deployment()
        self.assertEqual(previous["model"], "org/m")
        self.assertTrue(server.deployment_matches(previous, mine))
        self.assertFalse(server.deployment_matches(previous, {**mine, "HARNESS_HF_MODEL": "org/other"}))
        self.assertFalse(server.deployment_matches(previous, {**mine, "HARNESS_RUNTIME": "openshell"}))
        # Another state directory, port, container or gateway is another deployment, even for the same agent and model.
        for key, value in (("HARNESS_STATE_DIRNAME", ".other"), ("HARNESS_IR_PORT", "9010"), ("HARNESS_OVMS_REST_PORT", "9000"),
                           ("HARNESS_OVMS_CONTAINER", "other-ovms"), ("HARNESS_IR_CONTAINER", "other-ir"),
                           ("HARNESS_BACKEND_NETWORK", "other-net"), ("HARNESS_OPENSHELL_GATEWAY", "other")):
            self.assertFalse(server.deployment_matches(previous, {**mine, key: value}), key)
        status = server.Run("9", "status", [], values=mine)
        status.status = "succeeded"
        self.assertNotIn("deployment", status.summary()["result"])
        status.previous = previous
        self.assertEqual(status.summary()["result"]["deployment"], previous)
        finish("status", mine)
        self.assertEqual(app.last_deployment(), previous)
        finish("uninstall", {}, status="failed")
        self.assertEqual(app.last_deployment(), previous)
        finish("uninstall", {})
        self.assertIsNone(app.last_deployment())

    def test_a_failed_or_stopped_install_is_not_replaced_by_an_older_one(self):
        app = server.AppState()
        self.addCleanup(shutil.rmtree, app.tmpdir, ignore_errors=True)
        mine = {"HARNESS_AGENT": "hermes", "HARNESS_HF_MODEL": "org/m"}

        def finish(action, status):
            run = server.Run(str(len(app.runs) + 1), action, [], values=mine)
            run.status = status
            app.runs[run.id] = run

        finish("install", "succeeded")
        self.assertIsNotNone(app.last_deployment())
        for status in ("stopped", "failed"):
            finish("install", status)
            self.assertIsNone(app.last_deployment(), status)
        finish("install", "succeeded")
        self.assertIsNotNone(app.last_deployment())

    def test_only_installs_and_inference_setups_describe_a_deployment(self):
        self.assertNotIn("agent", self.result({}, action="inference"))
        self.assertIn("endpoints", self.result({}, action="inference"))
        for action in ("status", "uninstall"):
            self.assertEqual(self.result({}, action=action), {"action": action, "outcome": "succeeded"})

    def test_warnings_of_a_succeeded_run_are_counted_because_status_always_exits_zero(self):
        lines = ["[INFO] x", "[WARN] Docker is not running or not installed", "[WARNING] y"]
        self.assertEqual(self.result({}, action="status", lines=lines), {"action": "status", "outcome": "succeeded", "warnings": 2})
        self.assertNotIn("warnings", self.result({}, action="status", lines=["[INFO] x"]))
        self.assertNotIn("warnings", self.result({}, status="failed", lines=lines))

    def test_a_failed_run_reports_its_first_error_line(self):
        result = self.result({}, status="failed", lines=["[INFO] start", "[ERROR] first", "[ERROR] second"])
        self.assertEqual(result, {"action": "install", "outcome": "failed", "error": "first"})
        self.assertEqual(self.result({}, status="stopped"), {"action": "install", "outcome": "stopped"})
        self.assertEqual(len(self.result({}, status="failed", lines=["[ERROR] " + "x" * 900])["error"]), 300)


class ProfileTests(unittest.TestCase):
    def test_round_trip_quotes_values(self):
        values = {
            "HARNESS_AGENT": "hermes",
            "HARNESS_OVMS_EXTRA_ARGS": "--log_level DEBUG",
            "HARNESS_MODEL_CONFIG_JSON": '{"url":"https://example.invalid/{name}.tar"}',
        }
        text = server.build_profile(values, "t")
        self.assertNotIn("version", text)
        self.assertIn('HARNESS_OVMS_EXTRA_ARGS="--log_level DEBUG"', text)
        self.assertIn("HARNESS_MODEL_CONFIG_JSON='{", text)
        self.assertEqual(server.parse_profile(text), values)

    def test_override_keeps_empty_values_and_base_drops_them(self):
        self.assertIn("HARNESS_AGENT=\n", server.build_profile({"HARNESS_AGENT": ""}, "t", override=True))
        self.assertNotIn("HARNESS_AGENT", server.build_profile({"HARNESS_AGENT": ""}, "t"))

    def test_value_with_both_quote_kinds_is_refused(self):
        with self.assertRaises(server.ProfileError):
            server.format_value("a \"b\" 'c'")

    def test_observability_cross_field_rules(self):
        on = {"HARNESS_OBS_ENABLE": "1", "HARNESS_AGENT": "hermes"}
        self.assertIsNone(server.observability_error({}))
        self.assertIsNone(server.observability_error(on))
        self.assertIsNone(server.observability_error({**on, "HARNESS_OBS_BACKEND": "jaeger", "HARNESS_OBS_CONTENT": "preview"}))
        cases = {
            "settings without the switch": {"HARNESS_OBS_BACKEND": "sqlite"},
            "harness options on the router": {**on, "HARNESS_OBS_TARGET": "router", "HARNESS_OBS_CONTENT": "full"},
            "endpoint without jaeger": {**on, "HARNESS_OBS_ENDPOINT": "http://collector.invalid:4318/v1/traces"},
            "harness target for dcode": {**on, "HARNESS_AGENT": "deepagents-code", "HARNESS_OBS_TARGET": "harness"},
            "default agent cannot preview with jaeger": {
                "HARNESS_OBS_ENABLE": "1", "HARNESS_OBS_BACKEND": "jaeger", "HARNESS_OBS_CONTENT": "preview"},
        }
        for name, values in cases.items():
            with self.subTest(name):
                self.assertIsNotNone(server.observability_error(values))

    def test_host_override_is_merged_before_the_observability_check(self):
        base = {"HARNESS_OBS_ENABLE": "1", "HARNESS_AGENT": "hermes", "HARNESS_OBS_BACKEND": "jaeger"}
        self.assertIsNone(server.observability_error(server.effective_values(base, {"HARNESS_OBS_BACKEND": ""})))
        merged = server.effective_values(base, {"HARNESS_OBS_ENABLE": ""})
        self.assertIsNotNone(server.observability_error(merged))

    def test_example_profiles_import_and_merge_cleanly(self):
        examples = os.path.join(ROOT, "examples", "profiles")

        def load(*parts):
            with open(os.path.join(examples, *parts), encoding="utf-8") as handle:
                return server.parse_profile(handle.read())

        base = load("base.profile")
        self.assertIsNone(server.observability_error(base))
        hosts = os.path.join(examples, "hosts")
        names = sorted(os.listdir(hosts))
        self.assertTrue(names)
        for name in names:
            with self.subTest(name):
                merged = server.effective_values(base, load("hosts", name))
                self.assertIsNone(server.observability_error(merged))

    def test_preview_flags_an_inconsistent_observability_setup_for_an_install_only(self):
        app = server.AppState()
        try:
            result = server.preview(app, {"base": {"HARNESS_OBS_ENABLE": "1", "HARNESS_OBS_ENDPOINT": "http://c.invalid:4318/v1/traces"}})
        finally:
            app.cleanup()
        self.assertEqual(result["errors"], {})
        self.assertIn("jaeger", result["install_error"])

    def test_parser_rejections(self):
        cases = {
            "a version line": "version=1\n",
            "unknown key": "HARNESS_NOPE=1\n",
            "secret": "HF_TOKEN=abc\n",
            "unverified switch": "HARNESS_ALLOW_UNVERIFIED_DCODE_INSTALL=1\n",
            "duplicate": "HARNESS_AGENT=hermes\nHARNESS_AGENT=openclaw\n",
            "spaces around equals": "HARNESS_AGENT = hermes\n",
            "expansion": "HARNESS_MODELS_DIR=$HOME/m\n",
            "backtick": "HARNESS_MODELS_DIR=`id`\n",
            "url credentials": "HARNESS_LLM_ROUTER_ENDPOINT=http://u:p@h/v1\n",
            "flag value": "SKIP_DOCKER=0\n",
            "unquoted space": "HARNESS_OVMS_EXTRA_ARGS=--a b\n",
            "bad port": "HARNESS_IR_PORT=70000\n",
            "relative path": "HARNESS_MODELS_DIR=models\n",
        }
        for name, text in cases.items():
            with self.subTest(name), self.assertRaises(server.ProfileError):
                server.parse_profile(text)

    def test_parser_accepts_crlf_comments_and_empty_values(self):
        text = "# note\r\n\r\nHARNESS_AGENT=hermes\r\nHARNESS_MODEL_PRECISION=\r\n"
        self.assertEqual(server.parse_profile(text), {"HARNESS_AGENT": "hermes", "HARNESS_MODEL_PRECISION": ""})
        self.assertEqual(server.parse_profile(""), {})

    def test_cross_field_rules(self):
        errors, _ = server.validate_values({"HARNESS_RUNTIME": "openshell", "HARNESS_BIND_HOST": "10.0.0.5"})
        self.assertIn("HARNESS_BIND_HOST", errors)
        _, warnings = server.validate_values({"HARNESS_AGENT": "hermes"})
        self.assertEqual(warnings, [])

    def test_a_port_used_twice_is_warned_about(self):
        _, warnings = server.validate_values({"HARNESS_OVMS_REST_PORT": "9000", "HARNESS_IR_PORT": "9000"})
        self.assertEqual(len(warnings), 1)
        self.assertIn("9000", warnings[0])
        _, warnings = server.validate_values({"HARNESS_IR_PORT": "8000"})
        self.assertEqual(len(warnings), 1, "a port that equals another setting's default counts")

    def test_host_names_may_not_differ_by_case_only(self):
        base = {"HARNESS_HF_MODEL": "org/m"}
        with self.assertRaises(server.ProfileError):
            server.build_export({"base": base, "hosts": {"edge": {}, "Edge": {}}})
        with self.assertRaises(server.ProfileError):
            server.build_export({"base": base, "hosts": {"h%d" % i: {} for i in range(server.MAX_ZIP_FILES)}})
        self.assertTrue(server.build_export({"base": base, "hosts": {"h%d" % i: {} for i in range(server.MAX_ZIP_FILES - 2)}}))

    def test_zip_import_refuses_duplicate_files(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("base.profile", "")
            archive.writestr("hosts/a.profile", "")
            archive.writestr("hosts/A.profile", "")
        with self.assertRaises(server.ProfileError):
            server.parse_profile_zip(base64.b64encode(buffer.getvalue()).decode())

    def test_required_settings_follow_the_other_choices(self):
        rules = server.required_rules
        self.assertEqual(set(rules({})), {"HARNESS_HF_MODEL"})
        self.assertEqual(set(rules({"HARNESS_RUNTIME": "openshell"})), {"HARNESS_HF_MODEL"})
        self.assertEqual(set(rules({"HARNESS_LLM_ROUTER_ENDPOINT": "http://h:1/v1"})), {"HARNESS_LLM_MODEL"})
        self.assertEqual(set(rules({"HARNESS_LLM_ROUTER_ENDPOINT": "http://h:1/v1", "HARNESS_HF_MODEL": "m"})), set())
        self.assertIn("HARNESS_MODEL_CONFIG_JSON", rules({"HARNESS_MODEL_HUB": "remote-url", "HARNESS_HF_MODEL": "m"}))
        self.assertIn("HARNESS_MODEL_TYPE", rules({"HARNESS_MODEL_HUB": "hls", "HARNESS_HF_MODEL": "m"}))
        external = {"HARNESS_LLM_ROUTER_ENDPOINT": "http://h:1/v1", "HARNESS_HF_MODEL": "m"}
        self.assertEqual(set(rules({**external, "HARNESS_MODEL_HUB": "remote-url"})), set())
        self.assertEqual(set(rules({**external, "HARNESS_MODEL_HUB": "hls"})), set())

    def test_remote_url_config_needs_a_url_key(self):
        base = {"HARNESS_MODEL_HUB": "remote-url", "HARNESS_HF_MODEL": "m"}
        self.assertEqual(server.missing_required(base), ["HARNESS_MODEL_CONFIG_JSON"])
        self.assertEqual(server.missing_required({**base, "HARNESS_MODEL_CONFIG_JSON": '{"task":"x"}'}), ["HARNESS_MODEL_CONFIG_JSON"])
        self.assertEqual(server.missing_required({**base, "HARNESS_MODEL_CONFIG_JSON": '{"url":"https://e.com/{name}.tar"}'}), [])

    def test_the_model_is_required_even_when_one_is_already_exported(self):
        self.assertEqual(server.missing_required({}), ["HARNESS_HF_MODEL"])
        self.assertEqual(server.missing_required({"HARNESS_HF_MODEL": "org/m"}), [])
        _, warnings = server.validate_values({"HARNESS_HF_MODEL": "org/model"})
        self.assertFalse(warnings)

    def test_host_override_is_checked_against_the_base(self):
        base = {"HARNESS_BIND_HOST": "10.0.0.5", "HARNESS_HF_MODEL": "org/model"}
        self.assertEqual(server.profile_issues(base, {})[:2], ({}, {}))
        _, host_errors, _ = server.profile_issues(base, {"HARNESS_RUNTIME": "openshell"})
        self.assertIn("HARNESS_BIND_HOST", host_errors)
        _, host_errors, warnings = server.profile_issues({"HARNESS_AGENT": "hermes"}, {"HARNESS_HF_MODEL": "org/model"})
        self.assertEqual((host_errors, warnings), ({}, []))
        with self.assertRaises(server.ProfileError):
            server.build_export({"base": base, "hosts": {"edge": {"HARNESS_RUNTIME": "openshell"}}})

    def test_clean_values_refuses_unknown_keys(self):
        with self.assertRaises(server.ProfileError):
            server.clean_values({"EVIL": "1"})

    def test_state_dirname_may_start_with_a_dot_but_not_be_a_path(self):
        for good in (".agent-harness-install", ".ahi-test", "ahi_state"):
            self.assertEqual(server.validate_values({"HARNESS_STATE_DIRNAME": good})[0], {}, good)
        for bad in (".", "..", "a/b", ""):
            if bad:
                self.assertIn("HARNESS_STATE_DIRNAME", server.validate_values({"HARNESS_STATE_DIRNAME": bad})[0], bad)
        self.assertIn("HARNESS_OVMS_CONTAINER", server.validate_values({"HARNESS_OVMS_CONTAINER": ".x"})[0])

    def test_downloader_values_cannot_carry_code(self):
        # get_model.sh pastes these into a Python script, so only plain tokens may pass.
        bad = {
            "HARNESS_MODEL_TYPE": ('llm";print(1);#', "LLM", "-x", "a b"),
            "HARNESS_MODEL_DEVICE": ('GPU";import os;#', "gpu", "HETERO:", "HETERO:GPU,", "CPU,GPU", "GPU x"),
            "HARNESS_MODEL_DOWNLOAD_REVISION": ('main";x=1;#', "a/../b", "..", "-rev", "a b", "a'b"),
            "HARNESS_HF_MODEL_REVISION": ('main";x=1;#', "a..b"),
            "HARNESS_MODEL_CONFIG_JSON": ("{\"a\":\"x'''+__import__('os')+'''\"}", "[]", "{bad"),
        }
        for key, values in bad.items():
            for value in values:
                self.assertIn(key, server.validate_values({key: value})[0], (key, value))
        good = {
            "HARNESS_MODEL_TYPE": ("llm", "text-to-image"),
            "HARNESS_MODEL_DEVICE": ("CPU", "GPU", "GPU.1", "NPU", "HETERO:GPU,CPU", "AUTO:GPU,CPU"),
            "HARNESS_MODEL_DOWNLOAD_REVISION": ("main", "v1.2.3", "refs/pr/3", "0123abcd"),
            "HARNESS_MODEL_CONFIG_JSON": ('{"url":"https://example.invalid/{name}.tar"}',),
        }
        for key, values in good.items():
            for value in values:
                self.assertNotIn(key, server.validate_values({key: value})[0], (key, value))

    def test_the_conversion_device_is_automatic_and_hub_settings_follow_the_exporter(self):
        device = server.FIELD_BY_KEY["HARNESS_MODEL_DEVICE"]
        self.assertTrue(device["auto"])
        self.assertEqual(device["default"], "")
        self.assertEqual(server.FIELD_BY_KEY["HARNESS_MODEL_CONFIG_JSON"]["show_if"], server.FIELD_BY_KEY["HARNESS_MODEL_TYPE"]["show_if"])

    def test_the_observability_endpoint_must_be_a_plain_url_with_a_valid_port(self):
        key = "HARNESS_OBS_ENDPOINT"
        for bad in ("http://h:4318/v1/traces?x=1", "http://h:0/", "http://h:65536/", "http://u:p@h:1/", "ftp://h/", "http://h/a b"):
            self.assertIn(key, server.validate_values({key: bad})[0], bad)
        for good in ("http://h:4318/v1/traces", "https://collector.example.com", "http://[::1]:4318/v1/traces"):
            self.assertNotIn(key, server.validate_values({key: good})[0], good)


@unittest.skipUnless(HAVE_BASH, "bash is required")
class LoaderAgreementTests(unittest.TestCase):
    """What the UI writes must always be accepted by the installer's own loader."""

    def loader(self, text):
        directory = tempfile.mkdtemp(prefix="ahi-ui-test-")
        try:
            path = os.path.join(directory, "p.profile")
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
            os.chmod(path, 0o600)
            result = subprocess.run(
                ["bash", os.path.join(ROOT, "scripts", "install.sh"), "--config", path, "--print-config"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                env=dict(os.environ, NO_COLOR="1"), timeout=60, check=False,
            )
            return result.returncode, result.stdout.decode()
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_generated_profile_is_accepted_and_applied(self):
        values = {
            "HARNESS_AGENT": "hermes",
            "HARNESS_OVMS_EXTRA_ARGS": "--log_level DEBUG",
            "HARNESS_MODEL_CONFIG_JSON": '{"url":"https://example.invalid/{name}.tar"}',
            "SKIP_GPU_CHECK": "1",
        }
        code, output = self.loader(server.build_profile(values, "t"))
        self.assertEqual(code, 0, output)
        self.assertIn("HARNESS_OVMS_EXTRA_ARGS=--log_level DEBUG", output)
        self.assertIn("SKIP_GPU_CHECK=1", output)

    def test_urls_inside_json_are_not_mistaken_for_credentials(self):
        text = "HARNESS_MODEL_CONFIG_JSON='{\"a\":\"http://x\",\"b\":\"y@z\"}'\n"
        self.assertIn("HARNESS_MODEL_CONFIG_JSON", server.parse_profile(text))
        code, output = self.loader(text)
        self.assertEqual(code, 0, output)

    def test_every_parser_rejection_is_a_loader_rejection(self):
        for text in (
            "version=1\n",
            "HF_TOKEN=abc\n",
            "HARNESS_AGENT=a\nHARNESS_AGENT=b\n",
            "HARNESS_MODELS_DIR=$HOME/m\n",
            "SKIP_DOCKER=0\n",
            "HARNESS_OVMS_EXTRA_ARGS=--a b\n",
        ):
            with self.subTest(text), self.assertRaises(server.ProfileError):
                server.parse_profile(text)
            self.assertNotEqual(self.loader(text)[0], 0, text)


class HttpSecurityTests(ServerTestCase):
    def test_requires_login(self):
        self.assertEqual(self.client.request("GET", "/")[0], 401)
        self.assertEqual(self.client.request("GET", "/api/schema")[0], 401)
        self.assertEqual(self.client.request("POST", "/api/preview", {})[0], 401)

    def test_wrong_token_is_refused(self):
        self.assertEqual(self.client.request("GET", "/?token=nope")[0], 403)

    def test_token_is_single_use(self):
        self.login()
        self.assertEqual(Client(self.port).request("GET", "/?token=" + self.app.token)[0], 403)

    def test_logged_in_tab_can_reuse_the_login_link(self):
        self.login()
        status, headers, _ = self.client.request("GET", "/?token=" + self.app.token)
        self.assertEqual((status, headers["Location"]), (303, "/"))

    def test_foreign_host_header_is_refused(self):
        self.login()
        self.assertEqual(self.client.request("GET", "/api/schema", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.client.request("GET", "/api/schema", headers={"Host": "localhost:%d" % self.port})[0], 200)

    def test_post_needs_same_origin_and_json(self):
        self.login()
        self.assertEqual(self.client.request("POST", "/api/preview", {}, headers={"Origin": "http://evil.example"})[0], 403)
        no_origin = http.client.HTTPConnection("127.0.0.1", self.port)
        no_origin.request("POST", "/api/preview", body="{}", headers={"Cookie": self.client.cookie, "Content-Type": "application/json"})
        self.assertEqual(no_origin.getresponse().status, 403)
        no_origin.close()
        self.assertEqual(
            self.client.request("POST", "/api/preview", "{}", headers={"Content-Type": "text/plain"}, json_body=False)[0], 400)

    def test_static_files_are_a_fixed_set_with_a_strict_policy(self):
        self.login()
        status, headers, body = self.client.request("GET", "/static/js/app.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers["Content-Type"])
        self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
        status, headers, _ = self.client.request("GET", "/static/css/styles.css")
        self.assertEqual(status, 200)
        self.assertIn("text/css", headers["Content-Type"])
        self.assertIn(b"agent-harness-install", self.client.request("GET", "/")[2])
        for path in ("/static/../server.py", "/static/server.py", "/..%2fserver.py", "/etc/passwd",
                     "/static/app.js", "/static/app.css", "/static/js/../../server.py"):
            self.assertEqual(self.client.request("GET", path)[0], 404, path)

    def test_every_asset_the_page_references_is_served(self):
        self.login()
        page = self.client.request("GET", "/")[2].decode()
        refs = re.findall(r'(?:src|href)="(/static/[^"]+)"', page)
        self.assertTrue(refs)
        for path in refs:
            self.assertEqual(self.client.request("GET", path)[0], 200, path)
        # Every file in the served set exists and is referenced by the page, so nothing is dead or missing.
        served = {path for path in server.STATIC_FILES if path != "/"}
        self.assertEqual(served, set(refs))
        for name, _ in server.STATIC_FILES.values():
            self.assertTrue(os.path.isfile(os.path.join(server.STATIC_DIR, name)), name)
        on_disk = {os.path.relpath(os.path.join(d, f), server.STATIC_DIR).replace(os.sep, "/")
                   for d, _, files in os.walk(server.STATIC_DIR) for f in files}
        self.assertEqual(on_disk, {name for name, _ in server.STATIC_FILES.values()})

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_every_script_the_page_loads_is_valid_javascript(self):
        for name, _ in server.STATIC_FILES.values():
            if name.endswith(".js"):
                result = subprocess.run(["node", "--check", os.path.join(server.STATIC_DIR, name)],
                                        capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 0, f"{name}: {result.stderr}")

    def test_help_text_lives_in_tooltips_and_action_change_clears_output(self):
        self.login()
        page = self.client.request("GET", "/")[2].decode()
        # Help is an (i) button, never a hint paragraph that stays on screen.
        buttons = re.findall(r"<button[^>]*info-btn[^>]*>", page)
        self.assertGreaterEqual(len(buttons), 4)
        for button in buttons:
            self.assertIn("data-tooltip=", button)
        for gone in ("uninstall-models", "chat-hint"):
            self.assertNotIn(gone, page)
        js = self.client.request("GET", "/static/js/components/run-panel.js")[2].decode()
        self.assertRegex(js, r"function clearOutput[\s\S]*?RunResult\.clear\(\)")
        self.assertRegex(js, r"'run-action'\)\.addEventListener\('change'[\s\S]{0,300}clearOutput\(\)")
        app = self.client.request("GET", "/static/js/app.js")[2].decode()
        self.assertIn("$('run-action').disabled = running", app)

    def test_schema_and_parse(self):
        self.login()
        status, schema = self.client.json("GET", "/api/schema")
        self.assertEqual(status, 200)
        self.assertEqual(len(schema["fields"]), len(server.FIELDS))
        status, parsed = self.client.json("POST", "/api/parse", {"text": "HARNESS_AGENT=hermes\n"})
        self.assertEqual((status, parsed["values"]), (200, {"HARNESS_AGENT": "hermes"}))
        status, parsed = self.client.json("POST", "/api/parse", {"text": "HARNESS_NOPE=1\n"})
        self.assertEqual(status, 400)
        self.assertIn("not a profile setting", parsed["error"])

    def test_preview_flags_field_errors_without_running_the_loader(self):
        self.login()
        status, data = self.client.json("POST", "/api/preview", {"base": {"HARNESS_IR_PORT": "99999"}})
        self.assertEqual(status, 200)
        self.assertIn("HARNESS_IR_PORT", data["errors"])
        self.assertIsNone(data["loader_ok"])

    @unittest.skipUnless(HAVE_BASH, "bash is required")
    def test_preview_runs_the_real_loader(self):
        self.login()
        _, data = self.client.json("POST", "/api/preview", {
            "base": {"HARNESS_AGENT": "hermes", "HARNESS_IR_PORT": "8888"},
            "host": {"HARNESS_IR_PORT": "9999"},
        })
        self.assertTrue(data["loader_ok"], data)
        self.assertIn("HARNESS_IR_PORT=9999", data["effective"])
        self.assertNotIn(self.app.tmpdir, data["effective"])

    @unittest.skipUnless(HAVE_BASH, "bash is required")
    def test_preview_names_the_source_only_when_a_host_is_selected(self):
        self.login()
        _, alone = self.client.json("POST", "/api/preview", {"base": {"HARNESS_IR_PORT": "8888"}})
        self.assertIn("HARNESS_IR_PORT=8888", alone["effective"])
        self.assertNotIn("# base", alone["effective"])
        self.assertTrue(alone["models_dir"].endswith("/models"))
        _, custom = self.client.json("POST", "/api/preview", {"base": {"HARNESS_MODELS_DIR": "/data/m"}})
        self.assertEqual(custom["models_dir"], "/data/m")
        _, both = self.client.json("POST", "/api/preview", {"base": {"HARNESS_IR_PORT": "8888"}, "host": {}})
        self.assertIn("# base", both["effective"])

    def test_export_zip_imports_back(self):
        self.login()
        body = {"base": {"HARNESS_AGENT": "hermes", "HARNESS_HF_MODEL": "org/m"}, "hosts": {"edge-01": {"HARNESS_IR_PORT": "9000", "HARNESS_AGENT": ""}}}
        _, _, data = self.client.request("POST", "/api/export", body)
        status, parsed = self.client.json("POST", "/api/parse", {"zip": base64.b64encode(data).decode()})
        self.assertEqual(status, 200)
        self.assertEqual(parsed["base"], body["base"])
        self.assertEqual(parsed["hosts"], body["hosts"])

    def test_zip_import_refuses_anything_else(self):
        self.login()
        for payload in (b"not a zip", self._zip({"evil.sh": "x"}), self._zip({"hosts/a.profile": ""}),
                        self._zip({"base.profile": "HARNESS_NOPE=1\n"})):
            status, parsed = self.client.json("POST", "/api/parse", {"zip": base64.b64encode(payload).decode()})
            self.assertEqual(status, 400, parsed)

    def test_zip_import_accepts_one_wrapping_folder(self):
        self.login()
        payload = self._zip({"p/base.profile": "HARNESS_AGENT=hermes\n", "p/hosts/a.profile": "HARNESS_IR_PORT=9000\n", "p/README.txt": "x"})
        status, parsed = self.client.json("POST", "/api/parse", {"zip": base64.b64encode(payload).decode()})
        self.assertEqual(status, 200, parsed)
        self.assertEqual(parsed["hosts"], {"a": {"HARNESS_IR_PORT": "9000"}})

    def test_zip_import_tolerates_bom_and_archive_junk(self):
        self.login()
        payload = self._zip({"p/base.profile": "\ufeffHARNESS_AGENT=hermes\n", "__MACOSX/p/._base.profile": "x", "p/.DS_Store": "x"})
        status, parsed = self.client.json("POST", "/api/parse", {"zip": base64.b64encode(payload).decode()})
        self.assertEqual(status, 200, parsed)
        self.assertEqual(parsed["base"], {"HARNESS_AGENT": "hermes"})

    def test_zip_import_reports_a_corrupt_entry(self):
        self.login()
        data = bytearray(self._zip({"base.profile": "HARNESS_AGENT=hermes\n" * 20}))
        data[data.find(b"PK\x03\x04") + 40] ^= 0xFF
        status, parsed = self.client.json("POST", "/api/parse", {"zip": base64.b64encode(bytes(data)).decode()})
        self.assertEqual(status, 400, parsed)

    @staticmethod
    def _zip(files):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for name, text in files.items():
                archive.writestr(name, text)
        return buffer.getvalue()

    def test_export_zip(self):
        self.login()
        body = {"base": {"HARNESS_AGENT": "hermes", "HARNESS_HF_MODEL": "org/m"}, "hosts": {"edge-01": {"HARNESS_IR_PORT": "9000"}}}
        status, headers, data = self.client.request("POST", "/api/export", body)
        self.assertEqual(status, 200)
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        self.assertEqual(sorted(names), ["README.txt", "base.profile", "hosts/edge-01.profile"])
        status, _, _ = self.client.request("POST", "/api/export", {"base": {"HARNESS_HF_MODEL": "org/m"}, "hosts": {"../evil": {}}})
        self.assertEqual(status, 400)

    def test_export_and_preview_report_missing_required_settings(self):
        self.login()
        status, _, data = self.client.request("POST", "/api/export", {"base": {"HARNESS_AGENT": "hermes"}, "hosts": {}})
        self.assertEqual(status, 400)
        self.assertIn(b"HARNESS_HF_MODEL", data)
        body = {"base": {"HARNESS_HF_MODEL": "org/m"}, "hosts": {"edge": {"HARNESS_MODEL_HUB": "hls"}}}
        status, _, data = self.client.request("POST", "/api/export", body)
        self.assertEqual(status, 400)
        self.assertIn(b"HARNESS_MODEL_TYPE", data)
        _, preview = self.client.json("POST", "/api/preview", {"base": {}})
        self.assertEqual(preview["missing"], ["HARNESS_HF_MODEL"])
        self.assertIn("HARNESS_HF_MODEL", preview["required"])

    def test_shutdown_sets_the_event(self):
        self.login()
        self.assertEqual(self.client.request("POST", "/api/shutdown", {})[0], 200)
        self.assertTrue(self.app.shutdown.wait(5))


@unittest.skipUnless(HAVE_BASH, "bash is required")
class RunTests(ServerTestCase):
    def setUp(self):
        super().setUp()
        self.fake_dir = tempfile.mkdtemp(prefix="ahi-ui-fake-")
        self.fake = os.path.join(self.fake_dir, "fake.sh")
        self.saved = (server.INSTALL_SCRIPT, server.UNINSTALL_SCRIPT, server.loader_effective)
        server.INSTALL_SCRIPT = server.UNINSTALL_SCRIPT = self.fake
        server.loader_effective = lambda paths, labels: (True, "")
        self.login()

    def tearDown(self):
        server.INSTALL_SCRIPT, server.UNINSTALL_SCRIPT, server.loader_effective = self.saved
        super().tearDown()
        shutil.rmtree(self.fake_dir, ignore_errors=True)

    def script(self, text):
        with open(self.fake, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("#!/usr/bin/env bash\n" + text)

    def events(self, run_id):
        status, _, data = self.client.request("GET", "/api/runs/%s/events" % run_id)
        self.assertEqual(status, 200)
        lines, done = [], None
        for block in data.decode().split("\n\n"):
            if block.startswith("event: done"):
                done = json.loads(block.split("data: ", 1)[1])
            elif block.startswith("data: "):
                lines.append(json.loads(block[6:]))
        return lines, done

    def test_install_run_streams_output_and_reports_status(self):
        self.script("printf 'args:%s\\n' \"$*\"\necho \"Docker group membership was just granted but isn't active in this shell\"\nexit 3\n")
        status, run = self.client.json("POST", "/api/run", {"action": "install", "base": {"HARNESS_AGENT": "hermes", "HARNESS_HF_MODEL": "org/m"}})
        self.assertEqual(status, 200, run)
        lines, done = self.events(run["id"])
        self.assertIn("--non-interactive", lines[0])
        self.assertIn("--config", lines[0])
        self.assertEqual((done["status"], done["code"]), ("failed", 3))
        self.assertTrue(done["notices"])
        self.assertNotIn("result", done)

    def test_the_done_event_carries_a_result_for_the_card(self):
        self.script("echo '[ERROR] no space left'\nexit 1\n")
        _, run = self.client.json("POST", "/api/run", {"action": "install", "base": {"HARNESS_HF_MODEL": "org/m"}})
        _, done = self.events(run["id"])
        self.assertEqual(done["result"], {"action": "install", "outcome": "failed", "error": "no space left"})
        self.script("echo ok\n")
        _, run = self.client.json("POST", "/api/run", {"action": "install", "base": {"HARNESS_AGENT": "hermes", "HARNESS_HF_MODEL": "org/m"}})
        _, done = self.events(run["id"])
        self.assertEqual((done["result"]["outcome"], done["result"]["agent"]), ("succeeded", "hermes"))
        self.assertEqual(self.client.json("GET", "/api/runs/current")[1]["result"]["agent"], "hermes")

    def test_install_and_inference_are_refused_without_the_required_settings(self):
        for action in ("install", "inference"):
            status, body = self.client.json("POST", "/api/run", {"action": action, "base": {"HARNESS_AGENT": "hermes"}})
            self.assertEqual(status, 400, action)
            self.assertIn("HARNESS_HF_MODEL", body["error"])
        self.assertEqual(os.listdir(self.app.tmpdir), [])
        self.script("echo ok\n")
        status, run = self.client.json("POST", "/api/run", {"action": "install", "base": {"HARNESS_AGENT": "hermes", "HARNESS_HF_MODEL": "org/m"}})
        self.assertEqual(status, 200, run)
        self.events(run["id"])

    def test_action_arguments(self):
        self.script("printf 'args:%s\\n' \"$*\"\n")
        _, run = self.client.json("POST", "/api/run", {"action": "inference", "base": {"HARNESS_HF_MODEL": "org/m"}})
        lines, done = self.events(run["id"])
        self.assertTrue(lines[0].endswith("inference"), lines)
        self.assertEqual(done["status"], "succeeded")

    def test_uninstall_needs_confirmation_and_passes_options(self):
        status, body = self.client.json("POST", "/api/run", {"action": "uninstall", "base": {}})
        self.assertEqual(status, 400)
        self.assertIn("confirm", body["error"])
        self.script("printf 'args:%s\\n' \"$*\"\n")
        _, run = self.client.json("POST", "/api/run", {
            "action": "uninstall", "base": {}, "options": {"confirm": "uninstall", "keep_models": True},
        })
        lines, _ = self.events(run["id"])
        self.assertIn("--yes", lines[0])
        self.assertIn("--keep-models", lines[0])

    def test_uninstall_keeps_models_unless_told_otherwise(self):
        self.script("printf 'args:%s\\n' \"$*\"\n")
        _, run = self.client.json("POST", "/api/run", {"action": "uninstall", "base": {}, "options": {"confirm": "uninstall"}})
        lines, _ = self.events(run["id"])
        self.assertIn("--keep-models", lines[0])
        self.assertNotIn("--delete-models", lines[0])

    def test_an_inconsistent_observability_setup_blocks_an_install_but_not_a_status_check_or_an_uninstall(self):
        base = {"HARNESS_HF_MODEL": "org/m", "HARNESS_OBS_BACKEND": "jaeger"}
        status, body = self.client.json("POST", "/api/run", {"action": "install", "base": base})
        self.assertEqual(status, 400)
        self.assertIn("Enable observability", body["error"])
        self.script("echo ok\n")
        _, run = self.client.json("POST", "/api/run", {"action": "status", "base": base})
        self.assertEqual(self.events(run["id"])[1]["status"], "succeeded")
        _, run = self.client.json("POST", "/api/run", {"action": "uninstall", "base": base, "options": {"confirm": "uninstall"}})
        self.assertEqual(self.events(run["id"])[1]["status"], "succeeded")
        self.assertEqual(self.client.request("POST", "/api/export", {"base": base, "hosts": {}})[0], 400)

    def test_stopping_a_run_before_its_process_exists_is_harmless(self):
        run = server.Run("1", "install", ["true"])
        self.assertIsNone(run.proc)
        run.stop()
        run._signal(signal.SIGTERM)
        run._kill_if_alive()
        self.assertTrue(run.stopped)

    def test_uninstall_options_follow_uninstall_sh(self):
        def run(base, options):
            return self.client.json("POST", "/api/run", {"action": "uninstall", "base": base, "options": {"confirm": "uninstall", **options}})
        self.script("printf 'args:%s\\n' \"$*\"\n")
        _, started = run({}, {"harness": "hermes", "keep_agent_data": True, "keep_models": False})
        lines, _ = self.events(started["id"])
        for flag in ("--yes", "--delete-models", "--keep-agent-data", "--harness hermes"):
            self.assertIn(flag, lines[0])
        self.assertNotIn("--keep-models", lines[0])
        self.assertEqual(run({}, {"sandbox_only": True})[0], 400)
        self.assertEqual(run({"HARNESS_RUNTIME": "openshell"}, {"keep_agent_data": True})[0], 400)
        self.assertEqual(run({}, {"harness": "../x"})[0], 400)
        _, sandbox = run({"HARNESS_RUNTIME": "openshell"}, {"sandbox_only": True, "harness": "openclaw"})
        lines, _ = self.events(sandbox["id"])
        self.assertIn("--sandbox-only", lines[0])

    def test_invalid_profile_and_unknown_action_are_refused(self):
        self.assertEqual(self.client.json("POST", "/api/run", {"action": "format", "base": {}})[0], 400)
        self.assertEqual(self.client.json("POST", "/api/run", {"action": "install", "base": {"HARNESS_IR_PORT": "x"}})[0], 400)

    @unittest.skipIf(os.name == "nt", "process groups are POSIX only")
    def test_one_run_at_a_time_and_stop(self):
        self.script("echo started\nexec sleep 60\n")
        status, run = self.client.json("POST", "/api/run", {"action": "install", "base": {"HARNESS_HF_MODEL": "org/m"}})
        self.assertEqual(status, 200, run)
        self.assertEqual(self.client.json("POST", "/api/run", {"action": "install", "base": {"HARNESS_HF_MODEL": "org/m"}})[0], 409)
        self.client.json("POST", "/api/runs/%s/stop" % run["id"], {})
        _, done = self.events(run["id"])
        self.assertEqual(done["status"], "stopped")

    def test_profile_files_are_private_and_removed_after_the_run(self):
        self.script("cat \"$2\"\nstat -c %a \"$2\"\n")
        _, run = self.client.json("POST", "/api/run", {"action": "install", "base": {"HARNESS_AGENT": "hermes", "HARNESS_HF_MODEL": "org/m"}})
        lines, _ = self.events(run["id"])
        self.assertIn("HARNESS_AGENT=hermes", lines)
        if os.name != "nt":
            self.assertIn("600", lines)
        self.assertFalse(os.path.exists(os.path.join(self.app.tmpdir, "job-1")))

    def test_a_rejected_run_leaves_no_job_directory(self):
        with self.assertRaises(server.ProfileError):
            server.build_run(self.app, {"action": "uninstall", "base": {}, "options": {"confirm": "uninstall", "harness": "bogus"}})
        self.assertEqual([name for name in os.listdir(self.app.tmpdir) if name.startswith("job-")], [])

    def test_current_run_can_be_found_again(self):
        self.assertEqual(self.client.json("GET", "/api/runs/current"), (200, None))
        self.script("echo hi\n")
        _, run = self.client.json("POST", "/api/run", {"action": "status", "base": {}})
        self.events(run["id"])
        status, current = self.client.json("GET", "/api/runs/current")
        self.assertEqual((status, current["id"], current["status"]), (200, run["id"], "succeeded"))

    def test_rejected_profile_leaves_no_job_directory(self):
        server.loader_effective = lambda paths, labels: (False, "nope")
        status, _ = self.client.json("POST", "/api/run", {"action": "install", "base": {"HARNESS_HF_MODEL": "org/m"}})
        self.assertEqual(status, 400)
        self.assertEqual(os.listdir(self.app.tmpdir), [])


if __name__ == "__main__":
    unittest.main()
