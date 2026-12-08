import json

from _support import IsolatedRepositoryTest

from codex_flow.config import load_config
from codex_flow.contracts import ExecutionPolicy, canonical_data, canonical_hash


class HybridConfigTests(IsolatedRepositoryTest):
    @property
    def global_config(self):
        return self.home / ".codex-flow" / "config.toml"

    @property
    def project_config(self):
        return self.repo / ".codex-flow.toml"

    def test_defaults_keep_openai_invariant_and_enable_hydrogen_advice(self):
        config = load_config(self.repo, {})
        self.assertEqual((config.policy.provider, config.policy.auth_mode), ("openai", "chatgpt"))
        self.assertTrue(config.policy.gemini_assistance)
        self.assertEqual(config.policy.gemini_model, "gemini-4-hydrogen-medium")
        self.assertEqual(config.origins["policy.gemini_assistance"], "default")
        self.assertEqual(config.origins["policy.gemini_model"], "default")

    def test_global_and_cli_can_enable_gemini_assistance_with_origins_and_revision_hash(self):
        baseline = load_config(self.repo, {})
        self.write(
            self.global_config,
            '[policy]\ngemini_assistance = true\ngemini_model = "gemini-4-hydrogen-medium"\n',
        )
        from_global = load_config(self.repo, {})
        self.assertTrue(from_global.policy.gemini_assistance)
        self.assertEqual(from_global.policy.gemini_model, "gemini-4-hydrogen-medium")
        self.assertEqual(from_global.origins["policy.gemini_assistance"], self.global_config)
        self.assertEqual(from_global.origins["policy.gemini_model"], self.global_config)
        self.assertNotEqual(from_global.revision_hash, baseline.revision_hash)

        from_cli = load_config(
            self.repo,
            {"policy": {"gemini_assistance": True, "gemini_model": "gemini-4-hydrogen-high"}},
        )
        self.assertTrue(from_cli.policy.gemini_assistance)
        self.assertEqual(from_cli.policy.gemini_model, "gemini-4-hydrogen-high")
        self.assertEqual(from_cli.origins["policy.gemini_assistance"], "cli")
        self.assertEqual(from_cli.origins["policy.gemini_model"], "cli")
        self.assertNotEqual(from_cli.revision_hash, from_global.revision_hash)

    def test_cli_alone_can_enable_when_global_leaves_disabled(self):
        config = load_config(
            self.repo,
            {"policy": {"gemini_assistance": True, "gemini_model": "gemini-4-hydrogen-low"}},
        )
        self.assertTrue(config.policy.gemini_assistance)
        self.assertEqual(config.policy.gemini_model, "gemini-4-hydrogen-low")
        self.assertEqual(config.origins["policy.gemini_assistance"], "cli")
        self.assertEqual(config.origins["policy.gemini_model"], "cli")

    def test_project_cannot_enable_gemini_assistance_without_global_authority(self):
        self.write(self.global_config, '[policy]\ngemini_assistance = false\n')
        self.write(
            self.project_config,
            '[policy]\ngemini_assistance = true\ngemini_model = "gemini-4-hydrogen-medium"\n',
        )
        with self.assertRaises(ValueError):
            load_config(self.repo, {})
        with self.assertRaises(ValueError):
            load_config(
                self.repo,
                {"policy": {"gemini_assistance": True, "gemini_model": "gemini-4-hydrogen-medium"}},
            )

    def test_project_can_disable_global_gemini_assistance(self):
        self.write(
            self.global_config,
            '[policy]\ngemini_assistance = true\ngemini_model = "gemini-4-hydrogen-medium"\n',
        )
        self.write(self.project_config, "[policy]\ngemini_assistance = false\n")
        config = load_config(self.repo, {})
        self.assertFalse(config.policy.gemini_assistance)
        self.assertEqual(config.policy.gemini_model, "gemini-4-hydrogen-medium")
        self.assertEqual(config.origins["policy.gemini_assistance"], self.project_config)
        self.assertEqual(config.origins["policy.gemini_model"], self.global_config)

    def test_invalid_types_and_models_are_rejected(self):
        for bad_bool in ("true", 1, 0, None, []):
            with self.subTest(gemini_assistance=bad_bool), self.assertRaises(ValueError):
                load_config(self.repo, {"policy": {"gemini_assistance": bad_bool}})

        for bad_model in (123, True, None, ["gemini-4-hydrogen-medium"]):
            with self.subTest(gemini_model=bad_model), self.assertRaises(ValueError):
                load_config(self.repo, {"policy": {"gemini_model": bad_model}})

        for bad_id in (
            "gpt-4o",
            "claude-3-5-sonnet",
            "auto",
            "gemini-",
            " gemini-4-hydrogen-medium",
            "gemini-4 hydrogen",
            "gemini-4\n",
        ):
            with self.subTest(bad_id=bad_id), self.assertRaises(ValueError):
                load_config(self.repo, {"policy": {"gemini_assistance": False, "gemini_model": bad_id}})
            with self.subTest(enabled_bad_id=bad_id), self.assertRaises(ValueError):
                load_config(self.repo, {"policy": {"gemini_assistance": True, "gemini_model": bad_id}})

        with self.assertRaises(ValueError):
            load_config(self.repo, {"policy": {"gemini_assistance": True, "gemini_model": ""}})

        with self.assertRaises(ValueError) as error:
            load_config(self.repo, {"policy": {"gemini_model": "sentinel-hidden-value"}})
        self.assertNotIn("sentinel-hidden-value", str(error.exception))

    def test_policy_roundtrip_preserves_fields_and_canonical_hash(self):
        self.write(
            self.global_config,
            '[policy]\nallow_quick = true\nallowed_tools = ["read"]\ngemini_assistance = true\ngemini_model = "gemini-4-hydrogen-medium"\n',
        )
        config = load_config(self.repo, {})
        encoded = json.dumps(canonical_data(config.policy), sort_keys=True)
        decoded = json.loads(encoded)
        restored = ExecutionPolicy(
            **{**decoded, "allowed_tools": tuple(decoded["allowed_tools"])}
        )
        self.assertEqual(restored, config.policy)
        self.assertEqual(canonical_hash(restored), canonical_hash(config.policy))
