import importlib.util
import sqlite3
from pathlib import Path

import pytest
import pytest_asyncio

REPO = Path(__file__).resolve().parents[1]


def load_seed():
    spec = importlib.util.spec_from_file_location("meridian_seed", REPO / "scripts" / "seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def db_file(tmp_path, monkeypatch):
    """Fresh seeded DB in a temp dir; real .env/OpenAI key can never leak into tests."""
    seed = load_seed()
    path, rb = tmp_path / "meridian.db", tmp_path / "runbooks"
    conn = sqlite3.connect(path)
    seed.init_db(conn)
    seed.seed_data(conn, rb)
    conn.close()
    monkeypatch.setenv("MERIDIAN_DB_PATH", str(path))
    monkeypatch.setenv("MERIDIAN_RUNBOOKS_DIR", str(rb))
    monkeypatch.setenv("OPENAI_API_KEY", "")
    from meridian.core import config

    config.get_settings.cache_clear()
    yield path
    config.get_settings.cache_clear()


@pytest_asyncio.fixture
async def app(db_file):
    from meridian.mcp import server

    await server.startup()
    yield server
    await server.shutdown()
