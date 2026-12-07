"""Open the installed agy CLI interactively; not a managed pipeline adapter."""
import os
from pathlib import Path
import shutil
import subprocess


def open_session(repo):
    repo = Path(repo).resolve(strict=True)
    if not repo.is_dir():
        raise ValueError('Choose an existing project folder.')
    executable = shutil.which('agy')
    if not executable:
        raise ValueError('agy is not installed or is not available on PATH.')
    if os.name != 'nt':
        raise ValueError('Opening an agy terminal is currently supported on Windows.')
    # The user explicitly opens a visible, independent interactive session.
    return subprocess.Popen([executable, '--effort', 'medium'], cwd=str(repo),
                            creationflags=subprocess.CREATE_NEW_CONSOLE).pid
