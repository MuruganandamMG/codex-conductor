"""Explicit, owned Windows installation; dry-run is the default."""
import argparse
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import venv
from uuid import uuid4

from .workspace import _safe_path

_MANIFEST = ".codex-flow-install.json"


def _hash(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _files(root):
    result = {}
    for path in root.rglob("*"):
        _safe_path(path)
        if path.is_file() and path.name != _MANIFEST:
            result[path.relative_to(root).as_posix()] = _hash(path)
    return result


def _verify(environment):
    manifest = environment / _MANIFEST
    if not manifest.is_file(): raise FileExistsError("Existing environment is not an owned codex-flow installation")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if data.get("schema") != 1 or data.get("environment") != str(environment):
        raise ValueError("Installation identity mismatch")
    skill = _safe_path(data["skill"])
    launcher = _safe_path(data["launcher"])
    if _files(environment) != data["environment_files"] or _files(skill) != data["skill_files"]:
        raise ValueError("Owned installation files changed; preserve and inspect them before upgrade/uninstall")
    if not launcher.is_file() or _hash(launcher) != data["launcher_hash"]:
        raise ValueError("Owned launcher changed; refusing replacement/removal")
    if data.get("runtime_python") is not None:
        runtime_python = _runtime_python(data["runtime_python"])
        if _hash(runtime_python) != data.get("runtime_python_hash"):
            raise ValueError("External runtime Python changed; refusing upgrade/removal")
    return data, skill, launcher


def _runtime_python(path):
    candidate = Path(path)
    if not candidate.is_absolute():
        raise ValueError("Runtime Python must be an absolute executable path")
    candidate = _safe_path(candidate)
    if any(char in str(candidate) for char in '%!^&\r\n'):
        raise ValueError("Runtime Python path contains unsupported batch expansion characters")
    if not candidate.is_file() or candidate.name.lower() != "python.exe":
        raise ValueError("Runtime Python must identify an existing python.exe file")
    return candidate


def _targets(source, environment, skill, launcher):
    source, environment, skill, launcher = map(_safe_path, (source, environment, skill, launcher))
    if not (source / "src/codex_flow/__init__.py").is_file() or not (source / "skills/codex-orchestrate/SKILL.md").is_file():
        raise ValueError("Source must contain the package and tracked orchestration skill")
    for path in (environment, skill, launcher):
        if len(path.parts) < 3 or path == source or path.is_relative_to(source):
            raise ValueError("Install targets must be explicit directories outside the source checkout")
    if environment.is_relative_to(skill) or skill.is_relative_to(environment) or launcher.is_relative_to(environment) or launcher.is_relative_to(skill):
        raise ValueError("Environment, skill and launcher targets must not overlap")
    if any(char in str(environment) for char in '%!^&\r\n'):
        raise ValueError("Environment path contains unsupported batch expansion characters")
    return source, environment, skill, launcher


def install(source: Path, environment: Path, skill: Path, launcher: Path, *, dry_run=True, schema_root=None,
            runtime_python=None):
    if not dry_run and (os.environ.get("CODEX_FLOW_WORKER") or os.environ.get("CODEX_FLOW_WORKER_RUN_ID")):
        raise PermissionError("Workers cannot install controller entry points")
    source, environment, skill, launcher = _targets(source, environment, skill, launcher)
    previous = None
    if environment.exists():
        previous, old_skill, old_launcher = _verify(environment)
        if (skill, launcher) != (old_skill, old_launcher):
            raise ValueError("Upgrade must retain the owned skill/launcher targets")
    elif skill.exists() or launcher.exists():
        raise FileExistsError("Skill or launcher collision; existing files were preserved")
    from .config import default_runtime_root
    selected_schema = _safe_path(schema_root if schema_root is not None else default_runtime_root())
    if previous and selected_schema != Path(previous["schema_root"]):
        raise ValueError("Upgrade requires the original runtime schema lease")
    if runtime_python is None and previous:
        runtime_python = previous.get("runtime_python")
    runtime_python = _runtime_python(runtime_python) if runtime_python is not None else None
    if runtime_python is not None and (runtime_python.is_relative_to(environment) or
                                       runtime_python.is_relative_to(skill) or
                                       environment.is_relative_to(runtime_python)):
        raise ValueError("External runtime Python must remain outside owned installation targets")
    runtime_python_hash = _hash(runtime_python) if runtime_python is not None else None
    result = {"dry_run": dry_run, "environment": str(environment), "skill": str(skill), "launcher": str(launcher),
              "schema_root": str(selected_schema) if selected_schema else None, "backup": None,
              "runtime_python": str(runtime_python) if runtime_python is not None else None}
    if dry_run: return result
    if schema_root is None:
        from .config import prepare_default_runtime_root
        prepare_default_runtime_root()
    from .privacy import ensure_private_root
    from .locks import file_lock
    ensure_private_root(selected_schema)
    with file_lock(selected_schema / ".schema.lock", exclusive=True, timeout=0):
        if runtime_python is not None and _hash(_runtime_python(runtime_python)) != runtime_python_hash:
            raise ValueError("External runtime Python changed before installation")
        if previous:
            # Validate again under the exclusive upgrade lease before moving owned files.
            _verify(environment)
            backup = _safe_path(environment.with_name(environment.name + ".backup-" + uuid4().hex))
            if backup.exists(): raise FileExistsError(backup)
            environment.rename(backup)
            (backup / "previous-skill").mkdir()
            for path in list(skill.iterdir()):
                path.rename(backup / "previous-skill" / path.name)
            launcher.rename(backup / "previous-launcher.cmd")
            skill.rmdir()
            result["backup"] = str(backup)
        elif environment.exists() or skill.exists() or launcher.exists():
            raise FileExistsError("Installation target appeared before mutation")
        environment.parent.mkdir(parents=True, exist_ok=True)
        venv.EnvBuilder(with_pip=False, symlinks=False).create(environment)
        package_target = environment / "Lib/site-packages/codex_flow"
        shutil.copytree(source / "src/codex_flow", package_target,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        skill.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source / "skills/codex-orchestrate", skill)
        launcher.parent.mkdir(parents=True, exist_ok=True)
        python = runtime_python or environment / "Scripts/python.exe"
        if runtime_python is None:
            command = '"' + str(python) + '" -B -m codex_flow %*\n'
        else:
            package_path = (environment / "Lib/site-packages").as_posix().encode("utf-8").hex()
            code = ("import runpy,sys;sys.path.insert(0,bytes.fromhex('" + package_path +
                    "').decode('utf-8'));sys.argv[0]='codex-flow';runpy.run_module('codex_flow',run_name='__main__')")
            command = '"' + str(python) + '" -B -I -c "' + code + '" %*\n'
        launcher.write_text('@echo off\n@rem codex-flow owned ' + uuid4().hex + '\n' + command, encoding="utf-8")
        manifest = {"schema": 1, "environment": str(environment), "skill": str(skill), "launcher": str(launcher),
                    "schema_root": str(selected_schema), "environment_files": _files(environment),
                    "skill_files": _files(skill), "launcher_hash": _hash(launcher)}
        if runtime_python is not None:
            manifest["runtime_python"] = str(runtime_python)
            manifest["runtime_python_hash"] = runtime_python_hash
        (environment / _MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return result


def uninstall(environment: Path, *, dry_run=True):
    if not dry_run and (os.environ.get("CODEX_FLOW_WORKER") or os.environ.get("CODEX_FLOW_WORKER_RUN_ID")):
        raise PermissionError("Workers cannot remove controller entry points")
    environment = _safe_path(environment)
    data, skill, launcher = _verify(environment)
    result = {"dry_run": dry_run, "environment": str(environment), "retained_run_data": data["schema_root"]}
    if dry_run: return result
    from .locks import file_lock
    schema_root = _safe_path(data["schema_root"])
    with file_lock(schema_root / ".schema.lock", exclusive=True, timeout=0):
        _verify(environment)
        # Absolute targets are checked against their exact owned manifest before deletion.
        for target, expected in ((environment, data["environment"]), (skill, data["skill"])):
            if _safe_path(target) != Path(expected) or len(target.parts) < 3:
                raise ValueError("Owned removal target changed")
        launcher.unlink()
        shutil.rmtree(skill)
        shutil.rmtree(environment)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Owned codex-flow installation (default: dry-run).")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--environment", type=Path, required=True)
    parser.add_argument("--skill-dir", type=Path)
    parser.add_argument("--launcher", type=Path)
    parser.add_argument("--runtime-root", type=Path)
    parser.add_argument("--runtime-python", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--uninstall", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.uninstall:
            result = uninstall(args.environment, dry_run=not args.apply)
        else:
            if not all((args.source, args.skill_dir, args.launcher)):
                parser.error("installation requires --source, --skill-dir and --launcher")
            result = install(args.source, args.environment, args.skill_dir, args.launcher,
                             schema_root=args.runtime_root, runtime_python=args.runtime_python,
                             dry_run=not args.apply)
        print(json.dumps(result, indent=2))
        return 0
    except (ValueError, OSError):
        print("Installation refused; targets/ownership/schema lease require attention.", file=sys.stderr)
        return 4


if __name__ == "__main__": raise SystemExit(main())
