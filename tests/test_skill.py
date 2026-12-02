import contextlib
import json
import io
import os
import shutil
from pathlib import Path
import tempfile
import unittest
import subprocess
import sys

import _support
from codex_flow.installer import install, uninstall


class SkillTest(unittest.TestCase):
    def setUp(self):
        self.source = Path(__file__).resolve().parents[1]
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.environment = self.tmp / "environment with spaces"
        self.skill = self.tmp / "skills" / "codex-orchestrate"
        self.launcher = self.tmp / "bin" / "codex-flow.cmd"

    def test_dry_run_has_no_mutations_and_foreign_collisions_are_preserved(self):
        result = install(self.source, self.environment, self.skill, self.launcher, dry_run=True)
        self.assertTrue(result["dry_run"])
        self.assertFalse(self.environment.exists())
        self.skill.mkdir(parents=True)
        (self.skill / "SKILL.md").write_text("foreign skill")
        with self.assertRaises(FileExistsError):
            install(self.source, self.environment, self.skill, self.launcher, dry_run=False, schema_root=self.tmp / "runtime")
        self.assertEqual((self.skill / "SKILL.md").read_text(), "foreign skill")

    def test_isolated_install_help_upgrade_and_uninstall_preserve_run_data(self):
        runtime = self.tmp / "run-data"
        runtime.mkdir()
        (runtime / "keep.txt").write_bytes(b"history")
        result = install(self.source, self.environment, self.skill, self.launcher, dry_run=False, schema_root=self.tmp / "runtime")
        python = self.environment / "Scripts" / "python.exe"
        completed = subprocess.run([str(python), "-B", "-m", "codex_flow", "--help"], capture_output=True, text=True)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("doctor", completed.stdout)
        version = subprocess.run([str(python), "-B", "-m", "codex_flow", "--version"],
                                 capture_output=True, text=True, timeout=20)
        from codex_flow import __version__
        self.assertEqual(version.returncode, 0, version.stderr)
        self.assertEqual(version.stdout.strip(), f"codex-flow {__version__}")
        self.assertFalse((self.tmp / "runtime" / "store.db").exists())
        powershell = shutil.which("pwsh") or shutil.which("powershell")
        if powershell:
            from codex_flow.store import Store
            from codex_flow.contracts import RunConfig, Budget, ExecutionPolicy
            store = Store(self.tmp / "runtime" / "store.db")
            run = store.create_run(RunConfig(self.tmp, Budget(), ExecutionPolicy(), {}, {}, "installed-fixture"), "query")
            env = {**os.environ, "CODEX_FLOW_TEST_LAUNCHER": str(self.launcher), "CODEX_FLOW_TEST_RUN": run.run_id,
                   "CODEX_FLOW_RUNTIME_ROOT": str(self.tmp / "runtime")}
            script = "& $env:CODEX_FLOW_TEST_LAUNCHER status $env:CODEX_FLOW_TEST_RUN --json\nexit $LASTEXITCODE"
            fresh = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", script],
                                   env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(fresh.returncode, 0, fresh.stderr)
            self.assertIn(run.run_id, fresh.stdout)
        self.assertNotIn("allow_implicit_invocation: false", (self.skill / "agents/openai.yaml").read_text())
        upgraded = install(self.source, self.environment, self.skill, self.launcher, dry_run=False, schema_root=self.tmp / "runtime")
        self.assertTrue(Path(upgraded["backup"]).is_dir())
        uninstall(self.environment, dry_run=False)
        self.assertFalse(self.environment.exists())
        self.assertFalse(self.skill.exists())
        self.assertFalse(self.launcher.exists())
        self.assertEqual((runtime / "keep.txt").read_bytes(), b"history")

    def test_default_schema_is_private_state_child_and_custom_override_is_exact(self):
        from unittest.mock import patch
        from codex_flow.config import default_runtime_root
        from codex_flow.controller import _store
        parent = self.tmp / "home" / ".codex-flow"
        parent.parent.mkdir(parents=True)
        with patch("pathlib.Path.home", return_value=self.tmp / "home"), patch.dict(os.environ, {}, clear=True):
            self.assertEqual(default_runtime_root(), parent / "state")
            result = install(self.source, self.environment, self.skill, self.launcher)
            self.assertEqual(Path(result["schema_root"]), parent / "state")
            store = _store(None, None)
            self.assertEqual(store.path, parent / "state" / "store.db")
            (parent / "config.toml").write_text("# ordinary configuration\n")
            self.assertEqual((parent / "config.toml").read_text(), "# ordinary configuration\n")
            self.assertEqual(_store(None, self.tmp / "explicit").path, self.tmp / "explicit" / "store.db")
        with patch.dict(os.environ, {"CODEX_FLOW_RUNTIME_ROOT": str(self.tmp / "environment-state")}):
            self.assertEqual(default_runtime_root(), self.tmp / "environment-state")

    def test_active_schema_lease_blocks_install_without_partial_files(self):
        from codex_flow.privacy import ensure_private_root
        from codex_flow.locks import file_lock, LockBusy
        schema = self.tmp / "runtime"
        ensure_private_root(schema)
        with file_lock(schema / ".schema.lock", exclusive=False):
            with self.assertRaises(LockBusy):
                install(self.source, self.environment, self.skill, self.launcher, dry_run=False, schema_root=schema)
        self.assertFalse(self.environment.exists())
        self.assertFalse(self.skill.exists())

    def test_modified_owned_launcher_is_preserved(self):
        install(self.source, self.environment, self.skill, self.launcher, dry_run=False, schema_root=self.tmp / "runtime")
        self.launcher.write_text("foreign replacement")
        with self.assertRaises(ValueError):
            uninstall(self.environment, dry_run=False)
        self.assertTrue(self.environment.is_dir())
        self.assertEqual(self.launcher.read_text(), "foreign replacement")

    def test_direct_base_python_launcher_isolated_and_upgrade_retains_selection(self):
        base = Path.home() / ".codex-flow" / "python-runtime" / "python.exe"
        if not base.is_file():
            self.skipTest("Owned direct base Python runtime is not installed")
        schema = self.tmp / "runtime"
        install(self.source, self.environment, self.skill, self.launcher, dry_run=False,
                schema_root=schema, runtime_python=base)
        manifest = json.loads((self.environment / ".codex-flow-install.json").read_text())
        self.assertEqual(manifest["runtime_python"], str(base.resolve()))
        self.assertEqual(len(manifest["runtime_python_hash"]), 64)
        launcher_text = self.launcher.read_text()
        self.assertIn('" -B -I -c "', launcher_text)
        self.assertNotIn(str(self.environment / "Lib/site-packages"), launcher_text)
        powershell = shutil.which("pwsh") or shutil.which("powershell")
        self.assertIsNotNone(powershell)
        env = {**os.environ, "PYTHONPATH": str(self.tmp / "poison")}
        script = "& $env:CODEX_FLOW_TEST_LAUNCHER --help\nexit $LASTEXITCODE"
        env["CODEX_FLOW_TEST_LAUNCHER"] = str(self.launcher)
        completed = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", script],
                                   cwd=self.tmp, env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("doctor", completed.stdout)
        upgraded = install(self.source, self.environment, self.skill, self.launcher, dry_run=False,
                           schema_root=schema)
        self.assertTrue(Path(upgraded["backup"]).is_dir())
        manifest2 = json.loads((self.environment / ".codex-flow-install.json").read_text())
        self.assertEqual(manifest2["runtime_python"], str(base.resolve()))
        uninstall(self.environment, dry_run=False)
        self.assertTrue(base.is_file())

    def test_external_runtime_change_blocks_upgrade_and_uninstall(self):
        from unittest.mock import patch
        runtime = self.tmp / "external" / "python.exe"
        runtime.parent.mkdir()
        runtime.write_bytes(b"synthetic runtime identity")
        with patch('codex_flow.installer._validate_staged'):
            install(self.source, self.environment, self.skill, self.launcher, dry_run=False,
                    schema_root=self.tmp / "runtime", runtime_python=runtime)
        runtime.write_bytes(b"changed external runtime identity")
        with self.assertRaisesRegex(ValueError, "External runtime Python changed"):
            install(self.source, self.environment, self.skill, self.launcher, dry_run=False,
                    schema_root=self.tmp / "runtime")
        with self.assertRaisesRegex(ValueError, "External runtime Python changed"):
            uninstall(self.environment, dry_run=False)
        self.assertTrue(self.environment.exists())
        self.assertTrue(self.launcher.exists())

    def test_runtime_python_path_is_absolute_and_batch_safe(self):
        with self.assertRaisesRegex(ValueError, "absolute"):
            install(self.source, self.environment, self.skill, self.launcher,
                    runtime_python=Path("python.exe"))
        bad = self.tmp / "runtime%bad" / "python.exe"
        bad.parent.mkdir()
        bad.write_bytes(b"synthetic")
        with self.assertRaisesRegex(ValueError, "batch expansion"):
            install(self.source, self.environment, self.skill, self.launcher,
                    runtime_python=bad)


if __name__ == "__main__": unittest.main()
