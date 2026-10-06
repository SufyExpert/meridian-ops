"""Incident lifecycle, idempotent creation, audit events."""
import json
import re
import sqlite3
from typing import Any

from meridian.core.db import get_db, utc_now_iso
from meridian.core.errors import ConflictError, InvalidInputError, NotFoundError
from meridian.domain.subscriptions import hub

SEVERITIES = ("P1", "P2", "P3", "P4")
STATUSES = ("open", "investigating", "mitigated", "resolved")
TRANSITIONS = {
    "open": {"investigating", "mitigated", "resolved"},
    "investigating": {"mitigated", "resolved", "open"},
    "mitigated": {"resolved", "investigating"},
    "resolved": {"open"},  # reopen
}
_ID_RE = re.compile(r"^INC-\d{4,}$")


def _check_id(incident_id: str) -> None:
    if not _ID_RE.match(incident_id or ""):
        raise InvalidInputError("incident_id must look like 'INC-1001'")


def _recompute_service_status(conn: sqlite3.Connection, service: str, now: str) -> str:
    sev = {r["severity"] for r in conn.execute(
        "SELECT severity FROM incidents WHERE service=? AND status!='resolved'", (service,))}
    status = "critical" if "P1" in sev else "degraded" if "P2" in sev else "healthy"
    conn.execute("UPDATE services SET status=?, last_updated=? WHERE name=?", (status, now, service))
    return status


async def _publish(incident_id: str) -> None:
    for uri in ("db://incidents/open", f"db://incidents/{incident_id}", "system://health"):
        await hub.publish(uri)


async def get_incident(incident_id: str, include_events: bool = False) -> dict[str, Any]:
    _check_id(incident_id)
    db = get_db()
    inc = await db.fetch_one("SELECT * FROM incidents WHERE id=?", (incident_id,))
    if not inc:
        raise NotFoundError(f"Incident '{incident_id}' not found")
    if include_events:
        rows = await db.fetch_all(
            "SELECT id, action, payload, timestamp FROM incident_events WHERE incident_id=? ORDER BY id", (incident_id,))
        for r in rows:
            r["payload"] = json.loads(r["payload"])
        inc["events"] = rows
    return inc


async def query_incidents(service=None, status=None, severity=None, limit: int = 20) -> list[dict]:
    if status and status not in STATUSES:
        raise InvalidInputError(f"status must be one of {STATUSES}")
    if severity and severity not in SEVERITIES:
        raise InvalidInputError(f"severity must be one of {SEVERITIES}")
    where, params = [], []
    for col, val in (("service", service), ("status", status), ("severity", severity)):
        if val:
            where.append(f"{col}=?")
            params.append(val)
    sql = "SELECT * FROM incidents" + (" WHERE " + " AND ".join(where) if where else "")
    sql += " ORDER BY created_at DESC LIMIT ?"
    params.append(max(1, min(int(limit), 100)))
    return await get_db().fetch_all(sql, params)


async def list_open() -> list[dict]:
    return await get_db().fetch_all(
        "SELECT * FROM incidents WHERE status!='resolved' ORDER BY severity, created_at DESC")


async def create_incident(service: str, title: str, severity: str, description: str,
                          idempotency_key: str | None = None, actor: str = "mcp-client") -> tuple[dict, bool]:
    """Returns (incident, created). Same idempotency_key returns the original incident."""
    title, description = (title or "").strip(), (description or "").strip()
    if not 1 <= len(title) <= 200:
        raise InvalidInputError("title must be 1-200 characters")
    if not 1 <= len(description) <= 4000:
        raise InvalidInputError("description must be 1-4000 characters")
    if severity not in SEVERITIES:
        raise InvalidInputError(f"severity must be one of {SEVERITIES}")
    if idempotency_key is not None and not 1 <= len(idempotency_key) <= 128:
        raise InvalidInputError("idempotency_key must be 1-128 characters")

    def _tx(conn: sqlite3.Connection) -> tuple[dict, bool]:
        if idempotency_key:
            ex = conn.execute("SELECT * FROM incidents WHERE idempotency_key=?", (idempotency_key,)).fetchone()
            if ex:
                return dict(ex), False
        if not conn.execute("SELECT 1 FROM services WHERE name=?", (service,)).fetchone():
            raise NotFoundError(f"Unknown service '{service}'")
        mx = conn.execute("SELECT MAX(CAST(SUBSTR(id,5) AS INTEGER)) AS m FROM incidents").fetchone()["m"]
        new_id = f"INC-{(mx or 1000) + 1:04d}"
        now = utc_now_iso()
        conn.execute(
            "INSERT INTO incidents (id, idempotency_key, service, title, severity, status, description, created_at, updated_at)"
            " VALUES (?,?,?,?,?,'open',?,?,?)",
            (new_id, idempotency_key, service, title, severity, description, now, now))
        conn.execute(
            "INSERT INTO incident_events (incident_id, action, payload, timestamp) VALUES (?,?,?,?)",
            (new_id, "CREATED", json.dumps({"severity": severity, "source": "mcp", "actor": actor}), now))
        _recompute_service_status(conn, service, now)
        return dict(conn.execute("SELECT * FROM incidents WHERE id=?", (new_id,)).fetchone()), True

    inc, created = await get_db().transaction(_tx)
    if created:
        await _publish(inc["id"])
    return inc, created


async def update_status(incident_id: str, new_status: str, note: str | None = None,
                        actor: str = "mcp-client") -> tuple[dict, bool, str]:
    """Returns (incident, changed, previous_status)."""
    _check_id(incident_id)
    if new_status not in STATUSES:
        raise InvalidInputError(f"status must be one of {STATUSES}")
    if note is not None and len(note) > 2000:
        raise InvalidInputError("note must be <= 2000 characters")

    def _tx(conn: sqlite3.Connection) -> tuple[dict, bool, str]:
        row = conn.execute("SELECT * FROM incidents WHERE id=?", (incident_id,)).fetchone()
        if not row:
            raise NotFoundError(f"Incident '{incident_id}' not found")
        prev = row["status"]
        if prev == new_status:
            return dict(row), False, prev  # idempotent no-op
        if new_status not in TRANSITIONS[prev]:
            raise ConflictError(f"Cannot move {incident_id} from '{prev}' to '{new_status}'. "
                                f"Allowed: {sorted(TRANSITIONS[prev])}")
        now = utc_now_iso()
        conn.execute("UPDATE incidents SET status=?, updated_at=? WHERE id=?", (new_status, now, incident_id))
        conn.execute(
            "INSERT INTO incident_events (incident_id, action, payload, timestamp) VALUES (?,?,?,?)",
            (incident_id, "STATUS_CHANGE",
             json.dumps({"from": prev, "to": new_status, "actor": actor, "note": note}), now))
        _recompute_service_status(conn, row["service"], now)
        return dict(conn.execute("SELECT * FROM incidents WHERE id=?", (incident_id,)).fetchone()), True, prev

    inc, changed, prev = await get_db().transaction(_tx)
    if changed:
        await _publish(incident_id)
    return inc, changed, prev
