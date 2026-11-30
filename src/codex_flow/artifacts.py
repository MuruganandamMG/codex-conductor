"""Immutable private evidence publication and integrity reconciliation."""
from hashlib import sha256
import os
from pathlib import Path
from uuid import uuid4
from .privacy import private_root, managed_file, validate_name
from .locks import file_lock


def _reference(name, data):
    return f'{name}:sha256:{sha256(data).hexdigest()}:{len(data)}'


def write_artifact(root: Path, name: str, data: bytes) -> str:
    validate_name(name)
    if name == '.artifacts.lock' or name.startswith('.staging-'):
        raise ValueError('Reserved artifact storage name')
    if not isinstance(data, bytes):
        raise TypeError('Artifact data must be bytes')
    root = Path(root)
    with private_root(root) as user, file_lock(root / '.artifacts.lock'):
        final = root / name
        if final.exists():
            with managed_file(final, user):
                current = final.read_bytes()
            if current != data:
                raise FileExistsError(name)
            return _reference(name, data)
        staging = root / f'.staging-{uuid4()}'
        try:
            with staging.open('xb') as output:
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
            with managed_file(staging, user):
                pass
            # Windows rename refuses an existing destination. Never replace evidence.
            staging.rename(final)
            with managed_file(final, user):
                if final.read_bytes() != data:
                    raise OSError('Published artifact verification failed')
            return _reference(name, data)
        finally:
            if staging.exists():
                staging.unlink()


def reconcile_artifacts(root: Path, references) -> tuple[str, ...]:
    root = Path(root)
    with private_root(root) as user, file_lock(root / '.artifacts.lock'):
        referenced = set()
        for reference in references:
            try:
                name, algorithm, digest, size = reference.split(':')
                validate_name(name)
                if algorithm != 'sha256':
                    raise ValueError('Unknown artifact hash')
            except (ValueError, AttributeError) as error:
                raise ValueError('Invalid artifact reference') from error
            with managed_file(root / name, user):
                data = (root / name).read_bytes()
            if _reference(name, data) != reference:
                raise OSError(f'Artifact integrity failure: {name}')
            referenced.add(name)
        orphans = []
        for path in root.iterdir():
            if path.name == '.artifacts.lock':
                continue
            with managed_file(path, user):
                pass
            if path.name not in referenced:
                orphans.append(path.name)
        return tuple(sorted(orphans))
