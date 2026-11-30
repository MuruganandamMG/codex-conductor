import asyncio
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

from _support import IsolatedRepositoryTest
from codex_flow.capabilities import probe_environment
from codex_flow.codex import run_stage
from codex_flow.config import load_config
from codex_flow.contracts import AttemptSpec, ContextBundle, Launcher, ModelCandidate, ModelSelection
from codex_flow import process


FIXTURE = Path(__file__).with_name("fixtures") / "fake_codex.py"
SESSION = "11111111-2222-4333-8444-555555555555"


class StageTests(IsolatedRepositoryTest):
    def setUp(self):
        super().setUp()
        self.artifacts = self.home / "private"
        self.artifacts.mkdir()
        self.fake = self.write(self.home / "fake.exe", "fixture-binary")
        self.launcher = Launcher(self.fake, hashlib.sha256(self.fake.read_bytes()).hexdigest(), "0.172.0")
        roles = {role: {"normal": [{"model": "fixture-model", "effort": "medium"}]}
                 for role in ("planning", "implementation", "review", "repair", "exploration")}
        self.config = load_config(self.repo, {"roles": roles})
        candidate = ModelCandidate("fixture-model", "medium", "available", "prior-synthetic-probe")
        self.selection = ModelSelection("implementation", "normal", candidate, "primary", "0.172.0",
                                        "openai", "chatgpt", self.config.revision_hash)
        self.spec = AttemptSpec(str(uuid4()), self.selection, self.launcher, self.repo, self.artifacts, 8)
        self.env = {"CODEX_HOME": str(self.home / ".codex"), "CoDeX_ApI_KeY": "unused-sentinel",
                    "OPENAI_ACCESS_TOKEN": "unused-sentinel"}
        self.context = ContextBundle("prompt λ\n", self.config, self.env)
        self.commands = []
        native_spawn = process._spawn
        def synthetic_spawn(argv, cwd, env):
            self.assertEqual(argv[0], str(self.fake))
            self.commands.append((argv, env.copy()))
            return native_spawn([sys.executable, str(FIXTURE), "codex", *argv[1:]], cwd, env)
        self.enterContext(patch.object(process, "_spawn", side_effect=synthetic_spawn))

    def stage(self, case="success", **spec_changes):
        self.write(self.repo / "case", case)
        return asyncio.run(run_stage(replace(self.spec, **spec_changes), self.context))

    def test_stage_uses_exact_selection_filters_and_private_login(self):
        self.write(self.home / ".codex/config.toml", '[mcp_servers."fixture.one"]\ncommand="unused"\n')
        result = self.stage()
        self.assertEqual((result.outcome, result.error, result.session_id), ("completed", None, SESSION))
        self.assertEqual(result.attempt_id, self.spec.attempt_id)
        self.assertEqual(result.output["summary"], "prompt λ\n")
        argv, env = self.commands[-1]
        self.assertEqual(argv[-1], "-")
        self.assertIn("exec", argv)
        for item in ("workspace-write", "fixture-model", 'model_reasoning_effort="medium"', 'model_provider="openai"',
                     'approval_policy="never"', 'approvals_reviewer="user"', "--ephemeral", "--output-schema"):
            self.assertIn(item, argv)
        for feature in ("hooks", "multi_agent", "multi_agent_v2", "apps", "plugins"):
            self.assertIn(("--disable", feature), list(zip(argv, argv[1:])))
        self.assertIn('mcp_servers={"fixture.one"={enabled=false}}', argv)
        self.assertFalse(any("bypass" in arg or arg in ("--no-daemon", "--remote", "--ignore-user-config")
                             or "forced_login_method" in arg for arg in argv))
        self.assertNotIn("unused-sentinel", repr(env))
        login_env = next(e for a, e in self.commands if "login" in a)
        self.assertEqual(login_env, env)

    def test_readonly_role_uses_fresh_context(self):
        result = self.stage(selection=replace(self.selection, role="exploration"))
        self.assertEqual(result.outcome, "completed", result)
        self.assertIn("read-only", self.commands[-1][0])
        self.assertNotIn("resume", self.commands[-1][0])

    def test_partial_unknown_and_failed_protocol_outcomes(self):
        cases = {"partial": "invalid-jsonl", "bad-schema": "invalid-output", "no-terminal": "missing-terminal",
                 "unknown-terminal": "unexpected-terminal", "no-final": "missing-output",
                 "failed": "turn-failed", "duplicate-session": "invalid-session",
                 "nonzero": "nonzero-exit", "wrong-session": "session-mismatch"}
        for case, expected in cases.items():
            with self.subTest(case=case):
                directory = self.artifacts / case
                directory.mkdir()
                changes = {"expected_session_id": str(uuid4())} if case == "wrong-session" else {}
                result = self.stage(case, artifact_dir=directory, **changes)
                self.assertEqual((result.outcome, result.error), ("failed", expected), result)

    def test_preflight_never_persists_key_status(self):
        result = self.stage("key-status")
        self.assertEqual(result.error, "subscription-auth-required")
        self.assertFalse(any("exec" in a for a, _ in self.commands))
        self.assertEqual(list(self.artifacts.iterdir()), [])
        self.assertNotIn("partial-test-key", repr(result))

    def test_rejects_profile_or_custom_provider_before_launch(self):
        for toml in ('profile="alternate"', 'model_provider="alternate"', 'chatgpt_base_url="https://fixture.invalid"',
                     '[model_providers.openai]\nbase_url="https://fixture.invalid"', 'forced_login_method="chatgpt"'):
            self.write(self.home / ".codex/config.toml", toml)
            with self.subTest(toml=toml):
                self.assertEqual(self.stage().error, "unapproved-auth-route")
                self.assertEqual(self.commands, [])

    def test_managed_effective_server_is_filtered_and_route_refused(self):
        result = self.stage("managed-route")
        self.assertEqual(result.error, "unapproved-auth-route")
        self.assertFalse(any("exec" in a for a, _ in self.commands))

    def test_required_plugin_tool_blocks_dispatch(self):
        result = self.stage(required_tools=("mcp__fixture__lookup",))
        self.assertEqual(result.error, "required-capability-unavailable")
        self.assertFalse(self.commands)

    def test_hash_change_stale_route_and_invalid_reviewer_session_block(self):
        for changes, expected in [
            ({"launcher": replace(self.launcher, sha256="bad")}, "launcher-changed"),
            ({"selection": replace(self.selection, config_revision_hash="old")}, "selection-mismatch"),
            ({"selection": replace(self.selection, role="review"), "expected_session_id": SESSION}, "invalid-session"),
        ]:
            with self.subTest(expected=expected):
                self.assertEqual(self.stage(**changes).error, expected)
                self.assertFalse(self.commands)

    def test_metadata_catalog_is_not_entitlement(self):
        with patch("codex_flow.capabilities.discover_launcher", return_value=self.launcher):
            os.environ.update(self.env)
            report = probe_environment(self.repo, self.config, live=True)
        self.assertIsNone(report.failure)
        self.assertEqual(report.catalog_pairs, (("fixture-model", "medium"),))
        self.assertEqual(report.candidates[0].status, "unverified")
        self.assertFalse(any("exec" in a for a, _ in self.commands))
        self.assertFalse(list(self.artifacts.iterdir()))
