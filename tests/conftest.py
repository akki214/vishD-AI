import os
import sys
import wave
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def write_wav(path: Path, seconds: float = 1.5, sr: int = 16000, freq: float = 220.0) -> Path:
    t = np.arange(int(seconds * sr)) / sr
    data = (0.3 * np.sin(2 * np.pi * freq * t) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(data.tobytes())
    return path


@pytest.fixture
def wav_bytes(tmp_path):
    return write_wav(tmp_path / "t.wav").read_bytes()


@pytest.fixture
def isolated_dirs(tmp_path, monkeypatch):
    from config import settings

    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("RESULTS_DIR", str(tmp_path / "results"))
    monkeypatch.setenv("KEEP_AUDIO_FILES", "true")
    monkeypatch.setenv("AUDIO_STORAGE_DIR", str(tmp_path / "audio_storage"))
    monkeypatch.setenv("LOGS_DIR", str(tmp_path / "logs"))
    settings.get_settings.cache_clear()
    yield tmp_path
    settings.get_settings.cache_clear()


@pytest.fixture
def pg(monkeypatch, isolated_dirs):
    """Real PostgreSQL. Set TEST_DATABASE_URL to a THROWAWAY database, e.g.
    postgresql+psycopg://user:pass@localhost:5432/vishguard_test"""
    pytest.importorskip("sqlalchemy")
    pytest.importorskip("psycopg")
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")
    from config import settings

    monkeypatch.setenv("DATABASE_URL", url)
    settings.get_settings.cache_clear()
    from database import connection
    from database.init_db import init_schema
    from sqlalchemy import text

    connection.reset_engine()
    init_schema()
    with connection.get_engine().begin() as c:
        c.execute(text("TRUNCATE analysis_results, audio_files, app_settings, prediction_history, "
                       "model_evaluations, auth_sessions, users RESTART IDENTITY CASCADE"))
    yield connection
    connection.reset_engine()
