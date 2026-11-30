from dataclasses import replace

from _support import IsolatedRepositoryTest

from codex_flow.config import load_config
from codex_flow.contracts import CapabilityReport, ModelCandidate, TaskSpec
from codex_flow.routing import select_model


class RoutingTests(IsolatedRepositoryTest):
    def setUp(self):
        super().setUp()
        self.overrides = {"roles": {"implementation": {
            "normal": [
                {"model": "ordinary", "effort": "low"},
                {"model": "approved-fallback", "effort": "low"},
                {"model": "second-fallback", "effort": "low"},
            ],
            "strong": [{"model": "approved-strong", "effort": "high"}],
        }}}
        self.config = load_config(self.repo, self.overrides)
        self.task = TaskSpec(id="T1", description="Implement module")
        self.primary = ModelCandidate("ordinary", "low", "available", "probe-1")
        self.fallback = ModelCandidate("approved-fallback", "low", "available", "probe-2")
        self.strong = ModelCandidate("approved-strong", "high", "available", "probe-3")

    def report(self, *candidates, **overrides):
        return CapabilityReport(
            cli_version="test-cli-version",
            candidates=candidates,
            **{
                "provider": "openai",
                "auth_mode": "chatgpt",
                "config_revision_hash": self.config.revision_hash,
                **overrides,
            },
        )

    def test_low_risk_uses_primary_and_records_effective_configuration(self):
        report = self.report(self.fallback, self.strong, self.primary)
        selection = select_model(self.task, "implementation", report, self.config)
        self.assertEqual(selection.candidate, self.primary)
        self.assertEqual(selection.rule, "normal")
        self.assertEqual(selection.provider, "openai")
        self.assertEqual(selection.cli_version, "test-cli-version")
        self.assertEqual(selection.config_revision_hash, self.config.revision_hash)

    def test_high_risk_uses_strong_pool(self):
        task = replace(self.task, risk="high")
        report = self.report(self.primary, self.strong)
        selection = select_model(task, "implementation", report, self.config)
        self.assertEqual(selection.rule, "strong")
        self.assertEqual(selection.candidate, self.strong)

    def test_unavailable_effort_cannot_dispatch_on_model_match(self):
        report = self.report(
            replace(self.primary, status="unavailable"),
            replace(self.primary, effort="medium"),
        )
        selection = select_model(self.task, "implementation", report, self.config)
        self.assertIsNone(selection.candidate)

    def test_verified_compatible_fallback_follows_approved_pool_order(self):
        report = self.report(
            replace(self.primary, status="unavailable"),
            replace(self.fallback, model="unapproved"),
            replace(self.fallback, model="second-fallback"),
            self.fallback,
        )
        self.assertEqual(select_model(self.task, "implementation", report, self.config).candidate, self.fallback)

    def test_missing_or_unverified_evidence_never_authorizes_fallback(self):
        for candidates in [(self.fallback,), (replace(self.primary, status="unverified"), self.fallback)]:
            with self.subTest(candidates=candidates):
                selection = select_model(self.task, "implementation", self.report(*candidates), self.config)
                self.assertIsNone(selection.candidate)

    def test_quota_or_authentication_blocks_even_a_verified_stronger_pair(self):
        task = replace(self.task, risk="high")
        for failure in ["quota", "authentication"]:
            with self.subTest(failure=failure):
                report = self.report(self.strong, self.fallback, failure=failure)
                selection = select_model(task, "implementation", report, self.config)
                self.assertIsNone(selection.candidate)
                self.assertEqual(selection.reason, failure)

    def test_strong_tier_with_no_approved_pair_does_not_invent_a_model(self):
        config = load_config(self.repo, {})
        report = self.report(self.strong, config_revision_hash=config.revision_hash)
        selection = select_model(
            replace(self.task, risk="high"), "implementation", report, config,
        )
        self.assertEqual(selection.rule, "strong")
        self.assertIsNone(selection.candidate)

    def test_routing_rejects_unverified_authentication_and_provider_mismatch(self):
        for overrides in [{"auth_mode": None}, {"auth_mode": "api-key"}, {"provider": "third-party"}]:
            with self.subTest(overrides=overrides):
                report = self.report(self.primary, **overrides)
                self.assertIsNone(select_model(self.task, "implementation", report, self.config).candidate)

    def test_route_requires_evidence_for_current_config_revision(self):
        report = self.report(self.primary, config_revision_hash="different-revision")
        selection = select_model(self.task, "implementation", report, self.config)
        self.assertIsNone(selection.candidate)
        self.assertEqual(selection.reason, "unverified-config-revision")

    def test_routing_rejects_positive_capability_evidence_from_another_repository(self):
        another_repo = self.repo.with_name("another-repo")
        another_repo.mkdir()
        config = load_config(another_repo, self.overrides)
        report = self.report(self.primary)
        selection = select_model(self.task, "implementation", report, config)
        self.assertIsNone(selection.candidate)
        self.assertEqual(selection.reason, "unverified-config-revision")
