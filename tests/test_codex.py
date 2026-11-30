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
from codex_flow.contracts import AttemptSpec, ContextBundle, Launcher, ModelCandidate, ModelSelection, canonical_data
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
                 "failed": "turn-failed", "quota": "quota-exhausted", "unsupported-model": "unsupported-model",
                 "rate-limited": "rate-limited", "duplicate-session": "invalid-session",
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

    def test_managed_server_discovered_by_effective_inventory_is_disabled(self):
        result = self.stage("managed-server")
        self.assertEqual(result.outcome, "completed", result)
        self.assertIn('mcp_servers={"managed.extra"={enabled=false}}', self.commands[-1][0])

    def test_enforced_feature_or_failed_metadata_blocks_dispatch(self):
        for case, expected in (("managed-enforced", "worker-controls-unverified"), ("bad-metadata", "discovery-unavailable")):
            with self.subTest(case=case):
                self.assertEqual(self.stage(case).error, expected)
                self.assertFalse(any("exec" in a for a, _ in self.commands))

    def test_effective_credential_store_is_pinned_for_login_and_exec(self):
        self.assertEqual(self.stage("credential-store").outcome, "completed")
        for argv, _ in self.commands:
            if "login" in argv or "exec" in argv:
                self.assertIn('cli_auth_credentials_store="keyring"', argv)

    def test_worker_reported_block_is_not_success(self):
        result = self.stage("blocked")
        self.assertEqual((result.error, result.session_id, result.output["status"]), ("stage-blocked", SESSION, "blocked"))

    def test_sensitive_context_cannot_be_serialized_as_an_attempt_spec(self):
        self.assertNotIn("unused-sentinel", repr(self.context))
        self.assertNotIn("unused-sentinel", repr(canonical_data(self.spec)))
        with self.assertRaises(ValueError):
            canonical_data(self.context)

    def test_cancellation_forwards_to_real_stage_before_deadline(self):
        async def scenario():
            event = asyncio.Event()
            self.write(self.repo / "case", "stage-sleep")
            task = asyncio.create_task(run_stage(self.spec, replace(self.context, cancel_event=event)))
            try:
                async with asyncio.timeout(5):
                    while not (self.repo / "exec-ready").exists():
                        await asyncio.sleep(0.01)
            finally:
                event.set()
            return await asyncio.wait_for(task, 3)
        result = asyncio.run(scenario())
        self.assertEqual(result.error, "cancelled")
        self.assertIsNotNone(result.identity.creation_filetime)
        self.assertTrue(result.stdout_path.exists())

    def test_whole_stage_timeout_retains_execution_identity_and_logs(self):
        result = self.stage("stage-sleep", timeout_s=2)
        self.assertEqual(result.error, "timeout")
        self.assertIsNotNone(result.identity.creation_filetime)
        self.assertTrue(result.stderr_path.exists())

    def test_review_and_plan_validate_the_role_specific_payload(self):
        review = {"version": 1, "candidate_fingerprint": "fixture", "outcome": "accepted", "findings": []}
        self.context = replace(self.context, prompt=json.dumps(review))
        result = self.stage("review", selection=replace(self.selection, role="review"))
        self.assertEqual(result.output, review)
        plan = {"version": 1, "requirements": [{"id": "r", "description": "fixture"}], "groups": [],
                "tasks": [{"id": "t", "description": "fixture", "parent_group": None, "dependencies": [],
                           "write_scopes": [], "interface_contracts": [], "criterion_ids": ["c"], "check_ids": [],
                           "skills": [], "tools": [], "resources": [], "risk": "low", "priority": 0, "routing_hint": ""}],
                "criteria": [{"id": "c", "description": "fixture", "requirement_id": "r", "manual": True}], "checks": []}
        for invalid in (False, True):
            directory = self.artifacts / str(invalid)
            directory.mkdir()
            if invalid:
                plan["tasks"][0]["dependencies"] = ["t"]
            self.context = replace(self.context, prompt=json.dumps(plan))
            result = self.stage("plan", selection=replace(self.selection, role="planning"), artifact_dir=directory)
            self.assertEqual(result.error, "invalid-output" if invalid else None, result)

    def test_required_plugin_tool_blocks_dispatch(self):
        result = self.stage(required_tools=("mcp__fixture__lookup",))
        self.assertEqual(result.error, "required-capability-unavailable")
        self.assertFalse(self.commands)

    def test_review_requirements_distinguish_null_from_incomplete_or_restrictive_policy(self):
        cases = [
            ({}, "discovery-unavailable"),
            ({"requirements": []}, "discovery-unavailable"),
            ({"requirements": {"autoReview": {"requiredOnModels": ["fixture-model"]}}}, "managed-policy-conflict"),
            ({"requirements": {"allowedApprovalPolicies": ["on-request"]}}, "managed-policy-conflict"),
            ({"requirements": {"allowedSandboxModes": ["read-only"]}}, "managed-policy-conflict"),
            ({"requirements": {"defaultPermissions": "managed"}}, "managed-policy-conflict"),
            ({"requirements": {"allowedPermissionProfiles": {":workspace": False}}}, "managed-policy-conflict"),
            ({"requirements": {"featureRequirements": {"multi_agent_v2": True}}}, "managed-policy-conflict"),
            ({"requirements": {"allowedApprovalPolicies": ["never"]}}, "managed-reviewer-unverified"),
            ({"requirements": {"allowedLoginMethods": ["api", "chatgpt"]}}, "managed-reviewer-unverified"),
            ({"requirements": None}, None),
        ]
        for i, (envelope, expected) in enumerate(cases):
            with self.subTest(envelope=envelope):
                self.commands.clear()
                target = self.artifacts / str(i)
                target.mkdir()
                self.write(self.repo / "requirements-response.json", json.dumps(envelope))
                self.assertEqual(self.stage(artifact_dir=target).error, expected)
                self.assertEqual(any("exec" in a for a, _ in self.commands), expected is None)

    def test_review_local_reviewer_restriction_blocks_before_exec(self):
        self.env["PROGRAMDATA"] = str(self.home / "machine")
        self.write(self.home / "machine/OpenAI/Codex/requirements.toml",
                   'allowed_approvals_reviewers=["auto_review"]\nallowed_sandbox_modes=["read-only"]\n')
        self.assertEqual(self.stage().error, "managed-policy-conflict")
        self.assertFalse(any("exec" in a for a, _ in self.commands))

    def test_rereview_ambiguous_or_malformed_metadata_never_dispatches(self):
        wires = [
            '{"id":3,"result":{"requirements":{"allowedSandboxModes":["read-only"]},"requirements":null}}',
            '{"id":3,"result":{"requirements":{"featureRequirements":{"shell_tool":true,"shell_tool":false}}}}',
            '{"id":3,"result":{"requirements":{}},"result":{"requirements":null}}',
            '{"id":2,"id":3,"result":{"requirements":null}}',
            '[]', 'null',
            '{"id":3.0,"result":{"requirements":null}}',
            '{"id":3,"method":"notice","result":{"requirements":null}}',
            '{"id":3,"error":null,"result":{"requirements":null}}',
            '{"method":"notice","result":{"requirements":null}}\n{"id":3,"result":{"requirements":null}}',
        ]
        for i, wire in enumerate(wires):
            with self.subTest(wire=wire):
                self.commands.clear()
                target = self.artifacts / str(i)
                target.mkdir()
                self.write(self.repo / "requirements-wire.json", wire)
                self.assertEqual(self.stage(artifact_dir=target).error, "discovery-unavailable")
                self.assertFalse(any("exec" in a for a, _ in self.commands))

    def test_live_protocol_timestamped_notification_is_informational(self):
        self.write(self.repo / 'requirements-wire.json',
            '{"method":"remoteControl/status/changed","params":{},"emittedAtMs":123}\n'
            '{"id":3,"result":{"requirements":null}}')
        self.assertIsNone(self.stage().error)

    def test_resolved_official_chatgpt_default_is_not_a_custom_route(self):
        self.assertIsNone(self.stage('standard-chatgpt-base').error)
        custom = self.artifacts / 'custom'
        custom.mkdir()
        self.assertEqual(self.stage('custom-chatgpt-base', artifact_dir=custom).error,
                         'unapproved-auth-route')

    def test_review_required_shell_needs_positive_effective_feature(self):
        cfg = replace(self.config, policy=replace(self.config.policy, allowed_tools=("shell",)))
        self.context = replace(self.context, config=cfg)
        for case in ("shell-disabled", "success", "shell-enabled"):
            with self.subTest(case=case):
                self.commands.clear()
                target = self.artifacts / case
                target.mkdir()
                expected = "required-capability-unavailable" if case == "shell-disabled" else None
                self.assertEqual(self.stage(case, required_tools=("shell",), artifact_dir=target).error, expected)
                self.assertEqual(any("exec" in a for a, _ in self.commands), expected is None)
                if expected is None:
                    self.assertTrue(any("--enable" in argv and "shell_tool" in argv for argv, _ in self.commands))

    def test_review_private_metadata_disables_saved_remote_control(self):
        self.assertIsNone(self.stage().error)
        key = "CODEX_INTERNAL_APP_SERVER_REMOTE_CONTROL_DISABLED"
        self.assertTrue(all(env.get(key) == "1" for argv, env in self.commands if "app-server" in argv))
        self.assertTrue(all(key not in env for argv, env in self.commands if "app-server" not in argv))

    def test_review_reroute_retains_session_logs_and_workspace(self):
        result = self.stage("rerouted")
        self.assertEqual((result.outcome, result.error, result.session_id), ("failed", "model-rerouted", SESSION))
        self.assertIn(b"model rerouted:", result.stdout_path.read_bytes())
        self.assertIsNone(result.output)
        self.assertEqual((self.repo / "partial-edit").read_text(), "retained")

    def test_review_known_wire_shapes_are_required(self):
        for case in ("missing-id", "missing-usage", "malformed-usage", "missing-token-count", "malformed-turn-failure"):
            with self.subTest(case=case):
                target = self.artifacts / case
                target.mkdir()
                self.assertEqual(self.stage(case, artifact_dir=target).error, "invalid-jsonl")
        self.assertIsNone(self.stage("optional-cache-counter-absent").error)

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
