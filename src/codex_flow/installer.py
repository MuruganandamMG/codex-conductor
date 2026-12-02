"""Explicit, owned Windows installation; dry-run is the default."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import sysconfig
import tempfile
import urllib.request
from uuid import uuid4
import venv
import zipfile

from .workspace import _safe_path

_MANIFEST = ".codex-flow-install.json"
_LOCK_NAME = "requirements-ui.lock"
_REQ_RE = re.compile(r"^([A-Za-z0-9._-]+)==([^\s]+)(.*)$")
_HASH_RE = re.compile(r"^--hash=sha256:([0-9a-fA-F]{64})$")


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


def _canon_wheel_name(name):
    return re.sub(r"[-_.]+", "_", name).lower()


def _canon_pypi_name(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def _parse_ui_lock(lock_path):
    if not lock_path.is_file():
        raise ValueError(f"Missing UI dependency lockfile: {lock_path}")
    entries = []
    seen = set()
    for lineno, raw in enumerate(lock_path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        match = _REQ_RE.match(line)
        if not match:
            raise ValueError(f"Invalid requirement in {lock_path.name} line {lineno}: {raw}")
        name, version, rest = match.groups()
        hashes = []
        for token in rest.split():
            hmatch = _HASH_RE.match(token)
            if not hmatch:
                raise ValueError(f"Unsupported lock option in {lock_path.name} line {lineno}: {token}")
            hashes.append(hmatch.group(1).lower())
        if not hashes:
            raise ValueError(f"Missing sha256 hash in {lock_path.name} line {lineno}: {name}=={version}")
        canon = _canon_wheel_name(name)
        if canon in seen:
            raise ValueError(f"Duplicate package in {lock_path.name}: {name}")
        seen.add(canon)
        entries.append((name, version, tuple(hashes)))
    if not entries:
        raise ValueError(f"UI dependency lockfile is empty: {lock_path}")
    return entries


def _wheel_matches(path, name, version):
    if path.suffix.lower() != ".whl":
        return False
    parts = path.stem.split("-")
    if len(parts) not in (5, 6):
        return False
    dist, ver = parts[0], parts[1]
    if _canon_wheel_name(dist) != _canon_wheel_name(name) or ver != version:
        return False
    py_tag, abi_tag, plat_tag = parts[-3], parts[-2], parts[-1]
    py_ok = any(
        tag in py_tag.split(".")
        for tag in ("py3", f"py{sys.version_info.major}", f"cp{sys.version_info.major}{sys.version_info.minor}")
    )
    abi_ok = abi_tag in ("none", "abi3", f"cp{sys.version_info.major}{sys.version_info.minor}")
    plat = sysconfig.get_platform().replace("-", "_").replace(".", "_")
    plat_ok = plat_tag == "any" or plat in plat_tag.split(".")
    return py_ok and abi_ok and plat_ok


def _find_verified_wheel(directory, name, version, hashes):
    for candidate in sorted(directory.glob("*.whl")):
        _safe_path(candidate)
        if _wheel_matches(candidate, name, version):
            digest = _hash(candidate)
            if digest not in hashes:
                raise ValueError(f"Hash mismatch for wheel {candidate.name}")
            return candidate
    return None


def _download_wheel(name, version, hashes, cache_dir):
    meta_url = f"https://pypi.org/pypi/{_canon_pypi_name(name)}/{version}/json"
    req = urllib.request.Request(meta_url, headers={"User-Agent": "codex-flow-installer"})
    with urllib.request.urlopen(req, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))
    chosen = None
    for item in payload.get("urls", []):
        if item.get("packagetype") != "bdist_wheel":
            continue
        filename = item.get("filename", "")
        digest = item.get("digests", {}).get("sha256", "").lower()
        if filename and Path(filename).name == filename and digest in hashes and _wheel_matches(Path(filename), name, version):
            chosen = (filename, item["url"], digest)
            break
    if chosen is None:
        raise ValueError(f"No matching hash-verified wheel found on PyPI for {name}=={version}")
    filename, wheel_url, _ = chosen
    target = cache_dir / filename
    part = cache_dir / f"{filename}.part-{uuid4().hex}"
    try:
        dl_req = urllib.request.Request(wheel_url, headers={"User-Agent": "codex-flow-installer"})
        with urllib.request.urlopen(dl_req, timeout=60) as src, part.open("wb") as dst:
            shutil.copyfileobj(src, dst)
        if _hash(part) not in hashes:
            raise ValueError(f"Downloaded wheel hash mismatch for {filename}")
        part.replace(target)
        return target
    finally:
        if part.exists():
            part.unlink()


def _resolve_wheels(locked, *, wheelhouse=None):
    if wheelhouse is not None:
        wh = _safe_path(wheelhouse)
        if not wh.is_dir():
            raise ValueError(f"Wheelhouse must be an existing directory: {wh}")
        resolved = []
        for name, version, hashes in locked:
            found = _find_verified_wheel(wh, name, version, hashes)
            if found is None:
                raise ValueError(f"Missing wheel for {name}=={version} in wheelhouse: {wh}")
            resolved.append(found)
        return resolved

    cache_dir = _safe_path(Path(tempfile.gettempdir()) / "codex-flow-wheel-cache")
    cache_dir.mkdir(parents=True, exist_ok=True)
    resolved = []
    for name, version, hashes in locked:
        cached = None
        for candidate in sorted(cache_dir.glob("*.whl")):
            if _wheel_matches(candidate, name, version) and _hash(candidate) in hashes:
                cached = candidate
                break
        resolved.append(cached if cached is not None else _download_wheel(name, version, hashes, cache_dir))
    return resolved


def _unpack_wheel(wheel_path, site_packages):
    root = site_packages.resolve()
    with zipfile.ZipFile(wheel_path, "r") as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            rel = PurePosixPath(info.filename)
            if rel.is_absolute() or ".." in rel.parts or (rel.parts and ":" in rel.parts[0]):
                raise ValueError(f"Unsafe path in wheel {wheel_path.name}: {info.filename}")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError(f"Symlink entry not allowed in wheel {wheel_path.name}: {info.filename}")
            if "__pycache__" in rel.parts or rel.suffix == ".pyc":
                continue
            if rel.parts and rel.parts[0].endswith(".data"):
                if len(rel.parts) >= 3 and rel.parts[1] in ("purelib", "platlib"):
                    rel = PurePosixPath(*rel.parts[2:])
                else:
                    continue
            if not rel.parts:
                continue
            target = site_packages.joinpath(*rel.parts)
            if not target.resolve().is_relative_to(root):
                raise ValueError(f"Wheel entry escapes site-packages: {info.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info, "r") as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)


def _validate_staged(stage_site_packages, locked, runtime_python=None):
    pkg_hex = stage_site_packages.as_posix().encode("utf-8").hex()
    imports = ["import codex_flow"]
    if any(_canon_wheel_name(name) == "textual" for name, _, _ in locked):
        imports.append("import codex_flow.tui, textual, rich; from textual.app import App")
    code = (
        "import sys;assert sys.version_info >= (3,12), 'Python 3.12+ required';sys.path.insert(0,bytes.fromhex('" + pkg_hex + "').decode('utf-8'));"
        + ";".join(imports)
    )
    completed = subprocess.run(
        [str(runtime_python or sys.executable), "-B", "-I", "-c", code],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip() or f"exit {completed.returncode}"
        raise ValueError(f"Staged dependency validation failed: {detail}")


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
            runtime_python=None, wheelhouse=None):
    if not dry_run and (os.environ.get("CODEX_FLOW_WORKER") or os.environ.get("CODEX_FLOW_WORKER_RUN_ID")):
        raise PermissionError("Workers cannot install controller entry points")
    source, environment, skill, launcher = _targets(source, environment, skill, launcher)
    lock_path = source / _LOCK_NAME
    locked = _parse_ui_lock(lock_path)
    if wheelhouse is not None:
        wheelhouse = _safe_path(wheelhouse)
        if not wheelhouse.is_dir():
            raise ValueError(f"Wheelhouse must be an existing directory: {wheelhouse}")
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
    if previous and (environment.drive.lower() != skill.drive.lower() or environment.drive.lower() != launcher.drive.lower()):
        raise ValueError('Upgrade backup targets must share a volume; existing installation was preserved')
    runtime_python = _runtime_python(runtime_python) if runtime_python is not None else None
    if runtime_python is not None and (runtime_python.is_relative_to(environment) or
                                       runtime_python.is_relative_to(skill) or
                                       environment.is_relative_to(runtime_python)):
        raise ValueError("External runtime Python must remain outside owned installation targets")
    runtime_python_hash = _hash(runtime_python) if runtime_python is not None else None
    result = {"dry_run": dry_run, "environment": str(environment), "skill": str(skill), "launcher": str(launcher),
              "schema_root": str(selected_schema) if selected_schema else None, "backup": None,
              "runtime_python": str(runtime_python) if runtime_python is not None else None,
              "wheelhouse": str(wheelhouse) if wheelhouse is not None else None}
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
            # Validate again under the exclusive upgrade lease before staging/moving owned files.
            _verify(environment)

        environment.parent.mkdir(parents=True, exist_ok=True)
        stage_root = _safe_path(environment.with_name(environment.name + ".stage-" + uuid4().hex))
        stage_site_packages = stage_root / "site-packages"
        stage_skill = stage_root / "skill"
        backup = None
        backed_up = False
        created_env = False
        created_skill = False
        created_launcher = False
        try:
            stage_site_packages.mkdir(parents=True, exist_ok=False)
            shutil.copytree(source / "src/codex_flow", stage_site_packages / "codex_flow",
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            for wheel_path in _resolve_wheels(locked, wheelhouse=wheelhouse):
                _unpack_wheel(wheel_path, stage_site_packages)
            shutil.copytree(source / "skills/codex-orchestrate", stage_skill)
            _validate_staged(stage_site_packages, locked, runtime_python)

            if previous:
                backup = _safe_path(environment.with_name(environment.name + ".backup-" + uuid4().hex))
                if backup.exists(): raise FileExistsError(backup)
                environment.rename(backup)
                backed_up = True
                (backup / "previous-skill").mkdir()
                for path in list(skill.iterdir()):
                    path.rename(backup / "previous-skill" / path.name)
                launcher.rename(backup / "previous-launcher.cmd")
                skill.rmdir()
                result["backup"] = str(backup)
            elif environment.exists() or skill.exists() or launcher.exists():
                raise FileExistsError("Installation target appeared before mutation")

            try:
                venv.EnvBuilder(with_pip=False, symlinks=False).create(environment)
                created_env = True
                env_site_packages = environment / "Lib/site-packages"
                if env_site_packages.exists():
                    shutil.rmtree(_safe_path(env_site_packages))
                env_site_packages.parent.mkdir(parents=True, exist_ok=True)
                stage_site_packages.rename(env_site_packages)

                skill.parent.mkdir(parents=True, exist_ok=True)
                created_skill = True
                shutil.copytree(stage_skill, _safe_path(skill))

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
                created_launcher = True

                manifest = {"schema": 1, "environment": str(environment), "skill": str(skill), "launcher": str(launcher),
                            "schema_root": str(selected_schema), "environment_files": _files(environment),
                            "skill_files": _files(skill), "launcher_hash": _hash(launcher),
                            "ui_lock_hash": _hash(lock_path)}
                if runtime_python is not None:
                    manifest["runtime_python"] = str(runtime_python)
                    manifest["runtime_python_hash"] = runtime_python_hash
                (environment / _MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
            except BaseException:
                if created_launcher or launcher.exists():
                    if launcher.is_file():
                        launcher.unlink()
                if created_skill or skill.exists():
                    if skill.is_dir():
                        shutil.rmtree(_safe_path(skill), ignore_errors=True)
                if created_env or environment.exists():
                    if environment.is_dir():
                        shutil.rmtree(_safe_path(environment), ignore_errors=True)
                raise
        except BaseException:
            # Restore partial moves if backup publication itself failed, too.
            if backed_up and backup.is_dir():
                prev_skill = backup / "previous-skill"
                prev_launcher = backup / "previous-launcher.cmd"
                if prev_launcher.is_file():
                    launcher.parent.mkdir(parents=True, exist_ok=True)
                    prev_launcher.rename(launcher)
                if prev_skill.is_dir():
                    skill.mkdir(parents=True, exist_ok=True)
                    for path in list(prev_skill.iterdir()):
                        path.rename(skill / path.name)
                    prev_skill.rmdir()
                backup.rename(environment)
            raise
        finally:
            if stage_root.exists():
                shutil.rmtree(_safe_path(stage_root), ignore_errors=True)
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
    parser.add_argument("--wheelhouse", type=Path)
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
                             wheelhouse=args.wheelhouse, dry_run=not args.apply)
        print(json.dumps(result, indent=2))
        return 0
    except (ValueError, OSError, subprocess.SubprocessError, zipfile.BadZipFile):
        print("Installation refused; targets/ownership/schema lease require attention.", file=sys.stderr)
        return 4


if __name__ == "__main__": raise SystemExit(main())
