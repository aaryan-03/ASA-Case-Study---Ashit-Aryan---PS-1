import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from database import db
from src import config


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    """Tests never call an AI service or touch the demo database."""
    monkeypatch.setenv("EXTRACTOR", "offline")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "uploads")
    db.reset()
