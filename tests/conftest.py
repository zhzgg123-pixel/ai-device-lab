"""No test database or live CLI is opened by the offline tests."""

import os, uuid
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]
os.environ.update(
    LAB_DATA=str(ROOT / ".cache" / "unit" / uuid.uuid4().hex),
    LAB_PORT="18940",
    LAB_EXPERIMENTS="1",
    LAB_SCHEDULER="external",
)
from lab import settings, storage
from lab.platform import scheduler, proof
from lab.ai import routes


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    for mod in (settings, storage, scheduler, proof, routes):
        monkeypatch.setattr(mod, "VAR", tmp_path, raising=False)
    for mod in (settings, storage):
        monkeypatch.setattr(mod, "DB", tmp_path / "platform" / "lab.sqlite3")
    storage.bootstrap()
    with storage.db() as c:
        u = storage.one(c, 'SELECT id,name,role FROM users WHERE id="local"')
    return u
