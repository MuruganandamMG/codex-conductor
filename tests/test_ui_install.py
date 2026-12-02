import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.request

import _support
from codex_flow import installer
from codex_flow.installer import install, main, uninstall


def _populate_wheelhouse(source: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    locked = installer._parse_ui_lock(source / "requirements-ui.lock")
    for wheel_path in installer._resolve_wheels(locked):
        shutil.copy2(wheel_path, dest / wheel_path.name)


class UiInstallTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = Path(__file__).resolve().parents[1]
        cls._class_tmp = tempfile.TemporaryDirectory()
        cls.wheelhouse = Path(cls._class_tmp.name).resolve() / "wheelhouse"
        _populate_wheelhouse(cls.source, cls.wheelhouse)

    @classmethod
    def tearDownClass(cls):
        cls._class_tmp.cleanup()

    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.environment = self.tmp / "env with spaces"
        self.skill = self.tmp / "skills" / "codex-orchestrate"
        self.launcher = self.tmp / "bin" / "codex-flow.cmd"
        self.schema = self.tmp / "runtime"

    def test_wheelhouse_offline_install_packages_textual_and_manifests_all_files(self):
        with patch.object(urllib.request, "urlopen", side_effect=AssertionError("network must not be called")):
            result = install(
                self.source,
                self.environment,
                self.skill,
                self.launcher,
                dry_run=False,
                schema_root=self.schema,
                wheelhouse=self.wheelhouse,
            )
        self.assertFalse(result["dry_run"])
        self.assertEqual(Path(result["wheelhouse"]), self.wheelhouse)

        manifest = json.loads((self.environment / ".codex-flow-install.json").read_text(encoding="utf-8"))
        self.assertIn("ui_lock_hash", manifest)
        self.assertIn("Lib/site-packages/textual/__init__.py", manifest["environment_files"])
        self.assertIn("Lib/site-packages/rich/__init__.py", manifest["environment_files"])
        self.assertIn("Lib/site-packages/codex_flow/__init__.py", manifest["environment_files"])

        venv_python = self.environment / "Scripts" / "python.exe"
        completed = subprocess.run(
            [str(venv_python), "-B", "-c", "import codex_flow.tui, textual, rich; print(textual.__version__)"],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), "8.2.8")

        uninstall(self.environment, dry_run=False)
        self.assertFalse(self.environment.exists())
        self.assertFalse(self.skill.exists())
        self.assertFalse(self.launcher.exists())

    def test_external_runtime_isolated_import_of_textual(self):
        base = Path.home() / ".codex-flow" / "python-runtime" / "python.exe"
        if not base.is_file():
            self.skipTest("Owned direct base Python runtime is not installed")
        with patch.object(urllib.request, "urlopen", side_effect=AssertionError("network must not be called")):
            install(
                self.source,
                self.environment,
                self.skill,
                self.launcher,
                dry_run=False,
                schema_root=self.schema,
                runtime_python=base,
                wheelhouse=self.wheelhouse,
            )
        site_packages = (self.environment / "Lib" / "site-packages").as_posix().encode("utf-8").hex()
        code = (
            f"import sys; sys.path.insert(0, bytes.fromhex('{site_packages}').decode('utf-8')); "
            "import codex_flow.tui, textual, rich; print(textual.__version__)"
        )
        env = {**os.environ, "PYTHONPATH": str(self.tmp / "poison")}
        completed = subprocess.run(
            [str(base), "-B", "-I", "-c", code],
            cwd=self.tmp,
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), "8.2.8")
        uninstall(self.environment, dry_run=False)

    def test_missing_or_corrupt_wheelhouse_fails_before_touching_existing_install(self):
        install(
            self.source,
            self.environment,
            self.skill,
            self.launcher,
            dry_run=False,
            schema_root=self.schema,
            wheelhouse=self.wheelhouse,
        )
        before_manifest = (self.environment / ".codex-flow-install.json").read_text(encoding="utf-8")

        bad_wh = self.tmp / "bad-wheelhouse"
        shutil.copytree(self.wheelhouse, bad_wh)
        textual_whl = next(bad_wh.glob("textual-*.whl"))
        textual_whl.write_bytes(b"corrupted wheel bytes")
        with self.assertRaisesRegex(ValueError, "Hash mismatch"):
            install(
                self.source,
                self.environment,
                self.skill,
                self.launcher,
                dry_run=False,
                schema_root=self.schema,
                wheelhouse=bad_wh,
            )

        textual_whl.unlink()
        with self.assertRaisesRegex(ValueError, "Missing wheel"):
            install(
                self.source,
                self.environment,
                self.skill,
                self.launcher,
                dry_run=False,
                schema_root=self.schema,
                wheelhouse=bad_wh,
            )

        self.assertEqual((self.environment / ".codex-flow-install.json").read_text(encoding="utf-8"), before_manifest)
        self.assertEqual([p.name for p in self.tmp.glob("*.stage-*")], [])
        self.assertEqual([p.name for p in self.tmp.glob("*.backup-*")], [])

    def test_staged_validation_failure_preserves_existing_install(self):
        install(
            self.source,
            self.environment,
            self.skill,
            self.launcher,
            dry_run=False,
            schema_root=self.schema,
            wheelhouse=self.wheelhouse,
        )
        before_manifest = (self.environment / ".codex-flow-install.json").read_text(encoding="utf-8")

        with patch.object(installer, "_validate_staged", side_effect=ValueError("Staged dependency validation failed")):
            with self.assertRaisesRegex(ValueError, "Staged dependency validation failed"):
                install(
                    self.source,
                    self.environment,
                    self.skill,
                    self.launcher,
                    dry_run=False,
                    schema_root=self.schema,
                    wheelhouse=self.wheelhouse,
                )

        self.assertEqual((self.environment / ".codex-flow-install.json").read_text(encoding="utf-8"), before_manifest)
        self.assertEqual([p.name for p in self.tmp.glob("*.stage-*")], [])
        self.assertEqual([p.name for p in self.tmp.glob("*.backup-*")], [])

    def test_partial_backup_move_failure_restores_original_install(self):
        install(self.source,self.environment,self.skill,self.launcher,dry_run=False,
                schema_root=self.schema,wheelhouse=self.wheelhouse)
        before = installer._verify(self.environment)[0]
        rename = Path.rename
        def fail_launcher(path,target):
            if path == self.launcher and Path(target).name == 'previous-launcher.cmd':
                raise OSError('fixture backup move failed')
            return rename(path,target)
        with patch.object(Path,'rename',fail_launcher):
            with self.assertRaisesRegex(OSError,'fixture backup move failed'):
                install(self.source,self.environment,self.skill,self.launcher,dry_run=False,
                        schema_root=self.schema,wheelhouse=self.wheelhouse)
        self.assertEqual(installer._verify(self.environment)[0],before)
        self.assertEqual(list(self.tmp.glob('*.stage-*')),[])
        self.assertEqual(list(self.tmp.glob('*.backup-*')),[])

    def test_rollback_restores_previous_install_on_replace_failure(self):
        install(
            self.source,
            self.environment,
            self.skill,
            self.launcher,
            dry_run=False,
            schema_root=self.schema,
            wheelhouse=self.wheelhouse,
        )
        before_manifest = (self.environment / ".codex-flow-install.json").read_text(encoding="utf-8")
        before_launcher = self.launcher.read_bytes()

        with patch.object(installer.venv.EnvBuilder, "create", side_effect=OSError("simulated venv failure")):
            with self.assertRaisesRegex(OSError, "simulated venv failure"):
                install(
                    self.source,
                    self.environment,
                    self.skill,
                    self.launcher,
                    dry_run=False,
                    schema_root=self.schema,
                    wheelhouse=self.wheelhouse,
                )

        self.assertEqual((self.environment / ".codex-flow-install.json").read_text(encoding="utf-8"), before_manifest)
        self.assertEqual(self.launcher.read_bytes(), before_launcher)
        installer._verify(self.environment)
        self.assertEqual([p.name for p in self.tmp.glob("*.stage-*")], [])
        self.assertEqual([p.name for p in self.tmp.glob("*.backup-*")], [])

    def test_fresh_install_rollback_cleans_partial_targets_on_failure(self):
        with patch.object(installer.venv.EnvBuilder, "create", side_effect=OSError("simulated fresh failure")):
            with self.assertRaisesRegex(OSError, "simulated fresh failure"):
                install(
                    self.source,
                    self.environment,
                    self.skill,
                    self.launcher,
                    dry_run=False,
                    schema_root=self.schema,
                    wheelhouse=self.wheelhouse,
                )

        self.assertFalse(self.environment.exists())
        self.assertFalse(self.skill.exists())
        self.assertFalse(self.launcher.exists())
        self.assertEqual([p.name for p in self.tmp.glob("*.stage-*")], [])

    def test_cli_wheelhouse_dry_run_and_apply(self):
        base_args = [
            "--source", str(self.source),
            "--environment", str(self.environment),
            "--skill-dir", str(self.skill),
            "--launcher", str(self.launcher),
            "--runtime-root", str(self.schema),
            "--wheelhouse", str(self.wheelhouse),
        ]
        buf = io.StringIO()
        with patch.object(sys, "stdout", buf):
            rc = main(base_args)
        self.assertEqual(rc, 0)
        dry = json.loads(buf.getvalue())
        self.assertTrue(dry["dry_run"])
        self.assertEqual(Path(dry["wheelhouse"]), self.wheelhouse)
        self.assertFalse(self.environment.exists())

        buf = io.StringIO()
        with patch.object(sys, "stdout", buf):
            rc = main(base_args + ["--apply"])
        self.assertEqual(rc, 0)
        applied = json.loads(buf.getvalue())
        self.assertFalse(applied["dry_run"])
        self.assertTrue((self.environment / "Lib" / "site-packages" / "textual" / "__init__.py").is_file())

    def test_downloader_rejects_tampered_wheel_hash(self):
        cache_dir = self.tmp / "cache"
        cache_dir.mkdir()
        expected_hash = "a" * 64
        meta = json.dumps({
            "urls": [{
                "packagetype": "bdist_wheel",
                "filename": "mdurl-0.1.2-py3-none-any.whl",
                "url": "https://example.invalid/mdurl-0.1.2-py3-none-any.whl",
                "digests": {"sha256": expected_hash},
            }]
        }).encode("utf-8")

        class _FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        with patch.object(urllib.request, "urlopen", side_effect=[_FakeResp(meta), _FakeResp(b"tampered")]):
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                installer._download_wheel("mdurl", "0.1.2", (expected_hash,), cache_dir)
        self.assertEqual(list(cache_dir.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
