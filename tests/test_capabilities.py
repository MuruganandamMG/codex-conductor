from dataclasses import asdict
import json
import os
from pathlib import Path
from unittest.mock import patch

from _support import IsolatedRepositoryTest
from codex_flow.capabilities import discover_launcher, probe_environment, stage_environment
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
