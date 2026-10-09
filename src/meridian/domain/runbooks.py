"""Runbook reading, dry-run step planning (never executes), and disk reload."""
import asyncio
import re
from pathlib import Path

from meridian.core.db import get_db, utc_now_iso
from meridian.core.errors import InvalidInputError, NotFoundError
from meridian.core.logger import get_logger
from meridian.domain.subscriptions import hub

log = get_logger(__name__)
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{1,80}$")
MAX_FILE_BYTES = 64 * 1024
_STEP_RE = re.compile(r"^\s*(\d+)\.\s+(.*\S)\s*$")
_CMD_RE = re.compile(r"`([^`]+)`")


async def list_runbooks(service: str | None = None) -> list[dict]:
    if service:
        return await get_db().fetch_all(
            "SELECT slug, title, service, updated_at FROM runbooks WHERE service=? ORDER BY slug", (service,))
    return await get_db().fetch_all("SELECT slug, title, service, updated_at FROM runbooks ORDER BY slug")


async def get_runbook(slug: str) -> dict:
    if not SLUG_RE.match(slug or ""):
        raise InvalidInputError("invalid runbook slug")
    rb = await get_db().fetch_one("SELECT * FROM runbooks WHERE slug=?", (slug,))
    if not rb:
        raise NotFoundError(f"Runbook '{slug}' not found")
    return rb


def plan_steps(content: str) -> list[dict]:
    """Parse numbered steps. DRY RUN ONLY: commands are listed, never executed."""
    steps = []
    for line in content.splitlines():
        m = _STEP_RE.match(line)
        if m:
            steps.append({"step": int(m.group(1)), "text": m.group(2),
                          "commands": _CMD_RE.findall(m.group(2)), "executed": False})
    return steps


def parse_markdown(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        raise InvalidInputError("missing front matter")
    parts = text.split("---", 2)
    if len(parts) < 3:
        raise InvalidInputError("unterminated front matter")
    meta = {}
    for line in parts[1].splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip().lower()] = v.strip()
    if not meta.get("title") or not meta.get("service"):
        raise InvalidInputError("front matter needs 'title' and 'service'")
    body = parts[2].strip()
    if not body:
        raise InvalidInputError("empty body")
    return meta, body


def _read_dir(directory: Path) -> list[tuple[str, str | None, str]]:
    if not directory.is_dir():
        raise NotFoundError(f"Runbooks directory not found: {directory}")
    out = []
    for p in sorted(directory.glob("*.md")):
        if not SLUG_RE.match(p.stem):
            out.append((p.name, None, "invalid file name (use lowercase-slug.md)"))
        elif p.stat().st_size > MAX_FILE_BYTES:
            out.append((p.name, None, "file too large"))
        else:
            out.append((p.name, p.read_text(encoding="utf-8"), ""))
    return out


async def reload_from_disk(directory: Path) -> dict:
    files = await asyncio.to_thread(_read_dir, directory)
    services = {r["name"] for r in await get_db().fetch_all("SELECT name FROM services")}
    rows, skipped = [], []
    now = utc_now_iso()
    for name, text, err in files:
        if text is None:
            skipped.append({"file": name, "reason": err})
            continue
        try:
            meta, body = parse_markdown(text)
            if meta["service"] not in services:
                raise InvalidInputError(f"unknown service '{meta['service']}'")
            rows.append((name[:-3], meta["title"], meta["service"], body, now))
        except InvalidInputError as exc:
            skipped.append({"file": name, "reason": str(exc)})

    def _tx(conn):
        conn.executemany(
            "INSERT INTO runbooks (slug, title, service, content, updated_at) VALUES (?,?,?,?,?) "
            "ON CONFLICT(slug) DO UPDATE SET title=excluded.title, service=excluded.service, "
            "content=excluded.content, updated_at=excluded.updated_at", rows)

    if rows:
        await get_db().transaction(_tx)
    for r in rows:
        await hub.publish(f"db://runbooks/{r[0]}")
    log.info("runbooks reloaded: %d loaded, %d skipped", len(rows), len(skipped))
    return {"loaded": [r[0] for r in rows], "skipped": skipped, "directory": str(directory)}
