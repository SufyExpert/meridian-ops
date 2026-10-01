"""Async SQLite wrapper: one connection, one dedicated thread, WAL mode."""
import asyncio
import sqlite3
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Any, TypeVar

from meridian.core.logger import get_logger

T = TypeVar("T")
log = get_logger(__name__)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sqlite")
        self._conn: sqlite3.Connection | None = None

    async def _run(self, fn: Callable[..., T], *args: Any) -> T:
        loop = asyncio.get_running_loop()
        try:
            return await loop.run_in_executor(self._pool, partial(fn, *args))
        except sqlite3.Error:
            log.exception("SQLite error")
            raise

    # ---- thread-side helpers (run only on the DB thread) ----
    def _open(self) -> str:
        if self.path != ":memory:" and not Path(self.path).exists():
            raise RuntimeError(f"Database not found at {self.path}. Run: python scripts/seed.py")
        conn = sqlite3.connect(self.path, isolation_level=None)  # autocommit; explicit BEGIN for tx
        conn.row_factory = sqlite3.Row
        mode = conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA synchronous=NORMAL")
        has = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='incidents'").fetchone()
        if not has:
            conn.close()
            raise RuntimeError("Database schema missing. Run: python scripts/seed.py")
        self._conn = conn
        return mode

    def _all(self, sql: str, params: Sequence[Any]) -> list[dict]:
        return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def _one(self, sql: str, params: Sequence[Any]) -> dict | None:
        r = self._conn.execute(sql, params).fetchone()
        return dict(r) if r else None

    def _exec(self, sql: str, params: Sequence[Any]) -> int:
        return self._conn.execute(sql, params).rowcount

    def _tx(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        c = self._conn
        c.execute("BEGIN IMMEDIATE")
        try:
            result = fn(c)
            c.execute("COMMIT")
            return result
        except BaseException:
            c.execute("ROLLBACK")
            raise

    def _close(self) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None

    # ---- public async API ----
    async def connect(self) -> None:
        mode = await self._run(self._open)
        log.info("SQLite opened: %s (journal_mode=%s)", self.path, mode)

    async def fetch_all(self, sql: str, params: Sequence[Any] = ()) -> list[dict]:
        return await self._run(self._all, sql, params)

    async def fetch_one(self, sql: str, params: Sequence[Any] = ()) -> dict | None:
        return await self._run(self._one, sql, params)

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        return await self._run(self._exec, sql, params)

    async def transaction(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        """Run fn(conn) atomically on the DB thread."""
        return await self._run(self._tx, fn)

    async def close(self) -> None:
        await self._run(self._close)
        self._pool.shutdown(wait=True)


_db: Database | None = None


async def init_database(path: Path | str) -> Database:
    global _db
    if _db is None:
        db = Database(path)
        await db.connect()
        _db = db
    return _db


def get_db() -> Database:
    if _db is None:
        raise RuntimeError("Database not initialised (startup() not called)")
    return _db


async def close_database() -> None:
    global _db
    if _db is not None:
        db, _db = _db, None
        await db.close()
