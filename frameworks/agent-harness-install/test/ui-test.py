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
        with open(os.path.join(ROOT, "scripts", "lib", "config.sh"), encoding="utf-8") as handle:
            text = handle.read()
        block = re.search(r'_HARNESS_CONFIG_KEYS=" \\\n(.*?)"\n', text, re.S).group(1)
        allowlist = set(block.replace("\\", " ").split())
        self.assertEqual(allowlist, set(server.FIELD_BY_KEY))
        flags = set(re.search(r'_HARNESS_CONFIG_FLAG_KEYS="([^"]*)"', text).group(1).split())
        self.assertEqual(flags, server.FLAG_KEYS)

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


class ProfileTests(unittest.TestCase):
    def test_round_trip_quotes_values(self):
        values = {
            "HARNESS_AGENT": "hermes",
            "HARNESS_OVMS_EXTRA_ARGS": "--log_level DEBUG",
            "HARNESS_MODEL_CONFIG_JSON": '{"url":"https://example.invalid/{name}.tar"}',
        }
        text = server.build_profile(values, "t")
        self.assertTrue(text.startswith("version=1\n"))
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

    def test_preview_blocks_an_inconsistent_observability_setup(self):
        app = server.AppState()
        try:
            result = server.preview(app, {"base": {"HARNESS_OBS_ENABLE": "1", "HARNESS_OBS_ENDPOINT": "http://c.invalid:4318/v1/traces"}})
        finally:
            app.cleanup()
        self.assertIn("_", result["errors"])
        self.assertIsNone(result["loader_ok"])

    def test_parser_rejections(self):
        cases = {
            "missing version": "HARNESS_AGENT=hermes\n",
            "wrong version": "version=2\n",
            "unknown key": "version=1\nHARNESS_NOPE=1\n",
            "secret": "version=1\nHF_TOKEN=abc\n",
            "unverified switch": "version=1\nHARNESS_ALLOW_UNVERIFIED_DCODE_INSTALL=1\n",
            "duplicate": "version=1\nHARNESS_AGENT=hermes\nHARNESS_AGENT=openclaw\n",
            "spaces around equals": "version=1\nHARNESS_AGENT = hermes\n",
            "expansion": "version=1\nHARNESS_MODELS_DIR=$HOME/m\n",
            "backtick": "version=1\nHARNESS_MODELS_DIR=`id`\n",
            "url credentials": "version=1\nHARNESS_LLM_ROUTER_ENDPOINT=http://u:p@h/v1\n",
            "flag value": "version=1\nSKIP_DOCKER=0\n",
            "unquoted space": "version=1\nHARNESS_OVMS_EXTRA_ARGS=--a b\n",
            "bad port": "version=1\nHARNESS_IR_PORT=70000\n",
            "relative path": "version=1\nHARNESS_MODELS_DIR=models\n",
        }
        for name, text in cases.items():
            with self.subTest(name), self.assertRaises(server.ProfileError):
                server.parse_profile(text)

    def test_parser_accepts_crlf_comments_and_empty_values(self):
        text = "version=1\r\n# note\r\n\r\nHARNESS_AGENT=hermes\r\nHARNESS_MODEL_PRECISION=\r\n"
        self.assertEqual(server.parse_profile(text), {"HARNESS_AGENT": "hermes", "HARNESS_MODEL_PRECISION": ""})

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
            archive.writestr("base.profile", "version=1\n")
            archive.writestr("hosts/a.profile", "version=1\n")
            archive.writestr("hosts/A.profile", "version=1\n")
        with self.assertRaises(server.ProfileError):
            server.parse_profile_zip(base64.b64encode(buffer.getvalue()).decode())
    def test_required_settings_follow_the_other_choices(self):
        rules = server.required_rules
        self.assertEqual(set(rules({})), {"HARNESS_HF_MODEL"})
        self.assertEqual(set(rules({"HARNESS_RUNTIME": "openshell"})), set())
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

    def test_an_exported_model_stands_in_for_the_model_name_locally(self):
        saved = server.models_ready
        try:
            server.models_ready = lambda values: True
            self.assertEqual(server.missing_required({}), [])
            self.assertEqual(server.missing_required({}, local=False), ["HARNESS_HF_MODEL"])
            server.models_ready = lambda values: False
            self.assertEqual(server.missing_required({}), ["HARNESS_HF_MODEL"])
            self.assertEqual(server.missing_required({"HARNESS_HF_MODEL": "org/m"}), [])
        finally:
            server.models_ready = saved

    def test_models_ready_reads_the_models_config(self):
        directory = tempfile.mkdtemp(prefix="ahi-ui-models-")
        try:
            values = {"HARNESS_MODELS_DIR": directory}
            self.assertFalse(server.models_ready(values))
            with open(os.path.join(directory, "config.json"), "w", encoding="utf-8") as handle:
                handle.write('{"model_config_list":[{"config":{"name":"m","base_path":"m"}}]}')
            self.assertTrue(server.models_ready(values))
        finally:
            shutil.rmtree(directory, ignore_errors=True)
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
        text = "version=1\nHARNESS_MODEL_CONFIG_JSON='{\"a\":\"http://x\",\"b\":\"y@z\"}'\n"
        self.assertIn("HARNESS_MODEL_CONFIG_JSON", server.parse_profile(text))
        code, output = self.loader(text)
        self.assertEqual(code, 0, output)

    def test_every_parser_rejection_is_a_loader_rejection(self):
        for text in (
            "HARNESS_AGENT=hermes\n",
            "version=1\nHF_TOKEN=abc\n",
            "version=1\nHARNESS_AGENT=a\nHARNESS_AGENT=b\n",
            "version=1\nHARNESS_MODELS_DIR=$HOME/m\n",
            "version=1\nSKIP_DOCKER=0\n",
            "version=1\nHARNESS_OVMS_EXTRA_ARGS=--a b\n",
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
        status, headers, body = self.client.request("GET", "/static/app.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers["Content-Type"])
        self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
        self.assertIn(b"agent-harness-install", self.client.request("GET", "/")[2])
        for path in ("/static/../server.py", "/static/server.py", "/..%2fserver.py", "/etc/passwd"):
            self.assertEqual(self.client.request("GET", path)[0], 404, path)

    def test_schema_and_parse(self):
        self.login()
        status, schema = self.client.json("GET", "/api/schema")
        self.assertEqual(status, 200)
        self.assertEqual(len(schema["fields"]), len(server.FIELDS))
        status, parsed = self.client.json("POST", "/api/parse", {"text": "version=1\nHARNESS_AGENT=hermes\n"})
        self.assertEqual((status, parsed["values"]), (200, {"HARNESS_AGENT": "hermes"}))
        status, parsed = self.client.json("POST", "/api/parse", {"text": "HARNESS_AGENT=hermes\n"})
        self.assertEqual(status, 400)
        self.assertIn("version", parsed["error"])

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

    def test_preview_flags_use_of_the_exported_model(self):
        self.login()
        saved = server.models_ready
        try:
            for ready, base, expected in ((True, {}, True), (True, {"HARNESS_HF_MODEL": "org/m"}, False), (False, {}, False)):
                server.models_ready = lambda values, ready=ready: ready
                _, data = self.client.json("POST", "/api/preview", {"base": base})
                self.assertEqual(data["uses_exported_model"], expected)
        finally:
            server.models_ready = saved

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
        for payload in (b"not a zip", self._zip({"evil.sh": "x"}), self._zip({"hosts/a.profile": "version=1\n"}),
                        self._zip({"base.profile": "HARNESS_AGENT=hermes\n"})):
            status, parsed = self.client.json("POST", "/api/parse", {"zip": base64.b64encode(payload).decode()})
            self.assertEqual(status, 400, parsed)

    def test_zip_import_accepts_one_wrapping_folder(self):
        self.login()
        payload = self._zip({"p/base.profile": "version=1\nHARNESS_AGENT=hermes\n", "p/hosts/a.profile": "version=1\nHARNESS_IR_PORT=9000\n", "p/README.txt": "x"})
        status, parsed = self.client.json("POST", "/api/parse", {"zip": base64.b64encode(payload).decode()})
        self.assertEqual(status, 200, parsed)
        self.assertEqual(parsed["hosts"], {"a": {"HARNESS_IR_PORT": "9000"}})

    def test_zip_import_tolerates_bom_and_archive_junk(self):
        self.login()
        payload = self._zip({"p/base.profile": "\ufeffversion=1\nHARNESS_AGENT=hermes\n", "__MACOSX/p/._base.profile": "x", "p/.DS_Store": "x"})
        status, parsed = self.client.json("POST", "/api/parse", {"zip": base64.b64encode(payload).decode()})
        self.assertEqual(status, 200, parsed)
        self.assertEqual(parsed["base"], {"HARNESS_AGENT": "hermes"})

    def test_zip_import_reports_a_corrupt_entry(self):
        self.login()
        data = bytearray(self._zip({"base.profile": "version=1\nHARNESS_AGENT=hermes\n" * 20}))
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
        saved = server.models_ready
        server.models_ready = lambda values: False
        try:
            _, preview = self.client.json("POST", "/api/preview", {"base": {}})
        finally:
            server.models_ready = saved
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
        self.saved = (server.INSTALL_SCRIPT, server.UNINSTALL_SCRIPT, server.loader_effective, server.models_ready)
        server.INSTALL_SCRIPT = server.UNINSTALL_SCRIPT = self.fake
        server.loader_effective = lambda paths, labels: (True, "")
        server.models_ready = lambda values: True
        self.login()

    def tearDown(self):
        server.INSTALL_SCRIPT, server.UNINSTALL_SCRIPT, server.loader_effective, server.models_ready = self.saved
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
        status, run = self.client.json("POST", "/api/run", {"action": "install", "base": {"HARNESS_AGENT": "hermes"}})
        self.assertEqual(status, 200, run)
        lines, done = self.events(run["id"])
        self.assertIn("--non-interactive", lines[0])
        self.assertIn("--config", lines[0])
        self.assertEqual((done["status"], done["code"]), ("failed", 3))
        self.assertTrue(done["notices"])

    def test_install_and_inference_are_refused_without_the_required_settings(self):
        saved = server.models_ready
        server.models_ready = lambda values: False
        try:
            for action in ("install", "inference"):
                status, body = self.client.json("POST", "/api/run", {"action": action, "base": {"HARNESS_AGENT": "hermes"}})
                self.assertEqual(status, 400, action)
                self.assertIn("HARNESS_HF_MODEL", body["error"])
            self.assertEqual(os.listdir(self.app.tmpdir), [])
            server.models_ready = lambda values: True
            self.script("echo ok\n")
            status, run = self.client.json("POST", "/api/run", {"action": "install", "base": {"HARNESS_AGENT": "hermes"}})
            self.assertEqual(status, 200, run)
            self.events(run["id"])
        finally:
            server.models_ready = saved

    def test_action_arguments(self):
        self.script("printf 'args:%s\\n' \"$*\"\n")
        _, run = self.client.json("POST", "/api/run", {"action": "inference", "base": {}})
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

    def test_uninstall_options_follow_uninstall_sh(self):
        def run(base, options):
            return self.client.json("POST", "/api/run", {"action": "uninstall", "base": base, "options": {"confirm": "uninstall", **options}})
        self.script("printf 'args:%s\\n' \"$*\"\n")
        _, started = run({}, {"harness": "hermes", "keep_agent_data": True})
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
        status, run = self.client.json("POST", "/api/run", {"action": "install", "base": {}})
        self.assertEqual(status, 200, run)
        self.assertEqual(self.client.json("POST", "/api/run", {"action": "install", "base": {}})[0], 409)
        self.client.json("POST", "/api/runs/%s/stop" % run["id"], {})
        _, done = self.events(run["id"])
        self.assertEqual(done["status"], "stopped")

    def test_profile_files_are_private_and_removed_after_the_run(self):
        self.script("cat \"$2\"\nstat -c %a \"$2\"\n")
        _, run = self.client.json("POST", "/api/run", {"action": "install", "base": {"HARNESS_AGENT": "hermes"}})
        lines, _ = self.events(run["id"])
        self.assertIn("HARNESS_AGENT=hermes", lines)
        if os.name != "nt":
            self.assertIn("600", lines)
        self.assertFalse(os.path.exists(os.path.join(self.app.tmpdir, "job-1")))

    def test_current_run_can_be_found_again(self):
        self.assertEqual(self.client.json("GET", "/api/runs/current"), (200, None))
        self.script("echo hi\n")
        _, run = self.client.json("POST", "/api/run", {"action": "status", "base": {}})
        self.events(run["id"])
        status, current = self.client.json("GET", "/api/runs/current")
        self.assertEqual((status, current["id"], current["status"]), (200, run["id"], "succeeded"))

    def test_rejected_profile_leaves_no_job_directory(self):
        server.loader_effective = lambda paths, labels: (False, "nope")
        status, _ = self.client.json("POST", "/api/run", {"action": "install", "base": {}})
        self.assertEqual(status, 400)
        self.assertEqual(os.listdir(self.app.tmpdir), [])


if __name__ == "__main__":
    unittest.main()
