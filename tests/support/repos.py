"""Disposable Git fixtures; no user repositories are touched."""
import os
from pathlib import Path
import subprocess


def git(repo: Path, *args: str) -> bytes:
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_AUTHOR_NAME": "Fixture", "GIT_AUTHOR_EMAIL": "fixture@invalid",
           "GIT_COMMITTER_NAME": "Fixture", "GIT_COMMITTER_EMAIL": "fixture@invalid",
           "GIT_TERMINAL_PROMPT": "0"}
    return subprocess.run(["git", "-C", str(repo), *args], env=env,
                          check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout


def repository(root: Path, unborn: bool = False) -> Path:
    root.mkdir()
    git(root, "init", "-q")
    (root / ".gitignore").write_text("secret.env\n", encoding="utf-8")
    (root / "file.txt").write_bytes(b"original\n")
    (root / "remove.txt").write_bytes(b"delete me\n")
    if not unborn:
        git(root, "add", ".")
        git(root, "commit", "-qm", "initial")
    return root
