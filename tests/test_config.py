from dataclasses import FrozenInstanceError
import os

from _support import IsolatedRepositoryTest

from codex_flow.config import load_config


class ConfigTests(IsolatedRepositoryTest):
    @property
    def global_config(self):
        return self.home / ".codex-flow" / "config.toml"

    @property
    def project_config(self):
        return self.repo / ".codex-flow.toml"

    def test_default_budgets_and_admission_gate(self):
        config = load_config(self.repo, {})
        self.assertEqual(config.budget.max_repairs_per_task, 3)
        self.assertEqual(config.budget.max_repairs_per_run, 8)
        self.assertEqual(config.budget.max_model_calls, 80)
        self.assertEqual(config.budget.model_timeout_seconds, 1800)
        self.assertEqual(config.budget.check_timeout_seconds, 600)
        self.assertEqual(config.budget.max_executable_tasks, 200)
        self.assertEqual(config.budget.max_model_processes, 2)
        self.assertEqual(config.initial_model_processes, 1)

    def test_effective_values_follow_precedence_and_record_origins(self):
        self.write(self.global_config, "[budget]\nmax_model_calls = 60\nmax_repairs_per_run = 6\n")
        self.write(self.project_config, "[budget]\nmax_model_calls = 50\ncheck_timeout_seconds = 400\n")
        config = load_config(self.repo, {"budget": {"max_model_calls": 40}})
        self.assertEqual(config.budget.max_model_calls, 40)
        self.assertEqual(config.budget.check_timeout_seconds, 400)
        self.assertEqual(config.budget.max_repairs_per_run, 6)
        self.assertEqual(config.budget.model_timeout_seconds, 1800)
        self.assertEqual(config.origins["budget.max_model_calls"], "cli")
        self.assertEqual(config.origins["budget.check_timeout_seconds"], self.project_config)
        self.assertEqual(config.origins["budget.max_repairs_per_run"], self.global_config)
        self.assertEqual(config.origins["budget.model_timeout_seconds"], "default")

    def test_explicit_project_revision_produces_a_new_immutable_snapshot(self):
        self.write(self.project_config, "[budget]\nmax_model_calls = 50\n")
        selected = self.write(self.repo / "next.toml", "[budget]\nmax_model_calls = 25\n")
        old = load_config(self.repo, {})
        new = load_config(self.repo, {"project_config": selected.name})
        self.assertEqual(old.budget.max_model_calls, 50)
        self.assertEqual(new.budget.max_model_calls, 25)
        self.assertEqual(new.origins["budget.max_model_calls"], selected)
        self.assertNotEqual(old.revision_hash, new.revision_hash)
        with self.assertRaises(FrozenInstanceError):
            new.budget.max_model_calls = 26
        with self.assertRaises(ValueError):
            load_config(self.repo, {"project_config": "missing.toml"})

    def test_comments_and_toml_layout_preserve_revision_identity(self):
        self.write(self.project_config, "[budget]\nmax_model_calls = 50\n")
        first = load_config(self.repo, {})
        self.write(self.project_config, "# Display note\nbudget = { max_model_calls=50 }\n")
        self.assertEqual(load_config(self.repo, {}).revision_hash, first.revision_hash)

    def test_revision_uses_the_canonical_repository_scope(self):
        first = load_config(self.repo, {})
        child = self.repo / "child"
        child.mkdir()
        other = self.repo.with_name("different-repo")
        other.mkdir()
        self.assertEqual(load_config(child / "..", {}).revision_hash, first.revision_hash)
        self.assertNotEqual(load_config(other, {}).revision_hash, first.revision_hash)

    def test_nonpositive_noninteger_and_unknown_budgets_fail(self):
        for name, value in [
            ("max_repairs_per_task", 0), ("max_model_calls", -1),
            ("model_timeout_seconds", True), ("check_timeout_seconds", 1.5),
            ("max_executable_tasks", "200"), ("max_graph_nodes", 0),
            ("max_model_processes", 0), ("wrong_budget", 1),
        ]:
            with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                load_config(self.repo, {"budget": {name: value}})

    def test_project_can_narrow_global_policy(self):
        self.write(self.global_config, '[policy]\nallow_quick = true\nallowed_tools = ["read", "format"]\n')
        self.write(self.project_config, '[policy]\nallow_quick = false\nallowed_tools = ["read"]\n')
        policy = load_config(self.repo, {}).policy
        self.assertFalse(policy.allow_quick)
        self.assertEqual(policy.allowed_tools, ("read",))

    def test_project_cannot_enable_quick_or_new_tool_authority(self):
        self.write(self.global_config, '[policy]\nallowed_tools = ["read"]\n')
        for setting in ['allow_quick = true', 'allowed_tools = ["format"]']:
            with self.subTest(setting=setting), self.assertRaises(ValueError):
                self.write(self.project_config, f"[policy]\n{setting}\n")
                load_config(self.repo, {"policy": {"allow_quick": True, "allowed_tools": ["format"]}})

    def test_provider_and_authentication_are_pinned(self):
        for name, value in [
            ("provider", "third-party"), ("auth_mode", "api-key"), ("profile", "api-key"),
        ]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                load_config(self.repo, {"policy": {name: value}})
        policy = load_config(self.repo, {}).policy
        self.assertEqual((policy.provider, policy.auth_mode), ("openai", "chatgpt"))

    def test_role_pool_settings_are_independent(self):
        self.write(self.global_config, """
[roles.implementation]
normal = [{model = "global-implementation", effort = "low"}]
strong = [{model = "global-strong", effort = "medium"}]
[roles.review]
normal = [{model = "global-review", effort = "high"}]
""")
        self.write(self.project_config, """
[roles.implementation]
normal = [{model = "project-implementation", effort = "low"}]
""")
        config = load_config(self.repo, {"roles": {"review": {"normal": [
            {"model": "cli-review", "effort": "high"},
        ]}}})
        self.assertEqual(config.roles["implementation"].normal[0].model, "project-implementation")
        self.assertEqual(config.roles["implementation"].strong[0].model, "global-strong")
        self.assertEqual(config.roles["review"].normal[0].model, "cli-review")
        self.assertEqual(config.roles["planning"].strong, ())

    def test_inherits_only_codex_model_and_effort_as_unverified(self):
        codex_home = self.home / "custom-codex"
        os.environ["CODEX_HOME"] = str(codex_home)
        self.write(codex_home / "config.toml", """
model = "inherited-model"
model_reasoning_effort = "inherited-effort"
model_provider = "unrelated"
sandbox_mode = "danger-full-access"
secret = "sentinel-hidden-value"
""")
        config = load_config(self.repo, {})
        self.assertEqual(
            set(config.roles),
            {"exploration", "planning", "implementation", "repair", "review"},
        )
        for role in config.roles.values():
            candidate, = role.normal
            self.assertEqual((candidate.model, candidate.effort), ("inherited-model", "inherited-effort"))
            self.assertEqual(candidate.status, "unverified")
        self.assertEqual(config.policy.provider, "openai")
        self.assertNotIn("sentinel-hidden-value", repr(config.origins))

    def test_bad_config_does_not_echo_secret_values(self):
        self.write(self.global_config, '[policy]\nprovider = "sentinel-hidden-value"\n')
        with self.assertRaises(ValueError) as error:
            load_config(self.repo, {})
        self.assertNotIn("sentinel-hidden-value", str(error.exception))
