import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


class IsolatedRepositoryTest(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.home = Path(temporary) / "home"
        self.repo = Path(temporary) / "repo"
        self.home.mkdir()
        self.repo.mkdir()
        self.home = self.home.resolve()
        self.repo = self.repo.resolve()
        self.enterContext(patch.dict(os.environ, {
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
        }, clear=True))

    def write(self, path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path
