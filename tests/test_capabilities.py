import json
import os
from pathlib import Path
from unittest.mock import patch

from _support import IsolatedRepositoryTest
from codex_flow.capabilities import probe_environment, stage_environment
from codex_flow.config import load_config


class CapabilityTests(IsolatedRepositoryTest):
    def setUp(self):
        super().setUp()
        self.npm = self.home / "npm"
        self.package = self.npm / "node_modules/@openai/codex"
        self.native = self.package / "node_modules/@openai/codex-win32-x64"
        self.write(self.npm / "codex.cmd", "fixture shim: must never execute")
        self.write(self.package / "package.json", json.dumps({
            "name": "@openai/codex", "version": "0.172.0", "bin": {"codex": "bin/codex.js"},
            "optionalDependencies": {"@openai/codex-win32-x64": "npm:@openai/codex@0.172.0-win32-x64"},
        }))
        self.write(self.native / "package.json", json.dumps({
            "name": "@openai/codex", "version": "0.172.0-win32-x64", "os": ["win32"], "cpu": ["x64"],
        }))
        self.binary = self.write(self.native / "vendor/x86_64-pc-windows-msvc/bin/codex.exe", "fake")
        os.environ["PATH"] = str(self.npm)
        self.config = load_config(self.repo, {"roles": {"implementation": {
            "normal": [{"model": "fixture", "effort": "low"}]}}})

    def test_default_probe_reads_metadata_only(self):
        with patch("codex_flow.process._spawn", side_effect=AssertionError("process started")):
            report = probe_environment(self.repo, self.config)
        self.assertEqual(report.launcher.executable, self.binary)
        self.assertEqual(report.cli_version, "0.172.0")
        self.assertEqual(len(report.launcher.sha256), 64)
        self.assertEqual(report.candidates[0].status, "unverified")
        self.assertIsNone(report.auth_mode)
        self.assertEqual(report.catalog_pairs, ())

    def test_inconsistent_package_metadata_fails_closed(self):
        self.write(self.native / "package.json", '{"name":"unexpected"}')
        report = probe_environment(self.repo, self.config)
        self.assertIsNone(report.launcher)
        self.assertEqual(report.failure, "discovery-unavailable")

    def test_stage_environment_uses_saved_home_without_keys_or_injection(self):
        env = stage_environment({"CODEX_HOME": str(self.home), "SYSTEMROOT": "system",
                                 "coDeX_api_key": "fake", "oPenAI_Api_Key": "fake", "CODEX_ACCESS_TOKEN": "fake",
                                 "OPENAI_IDENTITY_TOKEN_FILE": "fake", "OPENAI_FEDERATION_RULE_ID": "fake",
                                 "SSH_AUTH_SOCK": "fake", "PYTHONPATH": "fake", "NODE_OPTIONS": "fake"})
        self.assertEqual(env["CODEX_HOME"], str(self.home))
        self.assertFalse(any(value == "fake" for value in env.values()))

    def test_subscription_rejects_endpoint_or_profile_environment(self):
        for key in ("OPENAI_BASE_URL", "OpenAI_Api_Base", "CODEX_PROFILE", "CHATGPT_BASE_URL", "CODEX_MODEL_PROVIDER"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                stage_environment({key: "fixture"})

    def test_nonlocal_executor_metadata_blocks_before_any_cli_start(self):
        self.write(self.home / ".codex/environments.toml", 'default="devbox"\n')
        with patch("codex_flow.process._spawn", side_effect=AssertionError("process started")):
            self.assertEqual(probe_environment(self.repo, self.config, live=True).failure, "nonlocal-executor")

    def test_controller_retains_system_proxy_for_saved_login(self):
        self.assertEqual(stage_environment({"https_proxy": "http://proxy.invalid:81"}),
                         {"HTTPS_PROXY": "http://proxy.invalid:81"})

    def test_private_server_startup_override_is_controller_owned(self):
        key = "CODEX_INTERNAL_APP_SERVER_REMOTE_CONTROL_DISABLED"
        self.assertNotIn(key, stage_environment({key.lower(): "0"}))

    def test_probe_reports_isolated_hooks_plugins_and_mcp_servers(self):
        self.write(
            self.home / ".codex/config.toml",
            '[mcp_servers."browseros-neo"]\n'
            'url = "http://127.0.0.1:9010/mcp"\n\n'
            "[hooks]\n"
            'session_start = ["echo test"]\n',
        )
        with patch("codex_flow.process._spawn", side_effect=AssertionError("process started")):
            report = probe_environment(self.repo, self.config)
        self.assertIsNone(report.failure)
        self.assertIn("hooks", report.disabled_features)
        self.assertIn("plugins", report.disabled_features)
        self.assertEqual(report.disabled_mcp_servers, ("browseros-neo",))
        self.assertFalse(any("127.0.0.1" in item or "http" in item or "9010" in item for item in report.disabled_mcp_servers))
