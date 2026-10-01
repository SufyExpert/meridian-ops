#!/usr/bin/env python3
"""Seed script for Meridian Ops MCP: schema (WAL), synthetic data, runbook files.

Usage:  python scripts/seed.py [--reset]
"""
import argparse
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:
    pass


def _path(env: str, default: str) -> Path:
    p = Path(os.getenv(env) or default)
    return p if p.is_absolute() else ROOT / p


DB_PATH = _path("MERIDIAN_DB_PATH", "data/meridian.db")
RUNBOOKS_DIR = _path("MERIDIAN_RUNBOOKS_DIR", "data/runbooks")
FMT = "%Y-%m-%dT%H:%M:%SZ"


def init_db(conn: sqlite3.Connection) -> None:
    cur = conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL;")
    cur.execute("PRAGMA foreign_keys=ON;")
    cur.executescript(
        """
    CREATE TABLE IF NOT EXISTS services (
        name TEXT PRIMARY KEY,
        display_name TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('healthy','degraded','critical')),
        version TEXT NOT NULL,
        last_updated TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS incidents (
        id TEXT PRIMARY KEY,
        idempotency_key TEXT UNIQUE,
        service TEXT NOT NULL,
        title TEXT NOT NULL,
        severity TEXT NOT NULL CHECK(severity IN ('P1','P2','P3','P4')),
        status TEXT NOT NULL CHECK(status IN ('open','investigating','mitigated','resolved')),
        description TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY(service) REFERENCES services(name)
    );
    CREATE TABLE IF NOT EXISTS incident_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        incident_id TEXT NOT NULL,
        action TEXT NOT NULL,
        payload TEXT NOT NULL,
        timestamp TEXT NOT NULL,
        FOREIGN KEY(incident_id) REFERENCES incidents(id)
    );
    CREATE TABLE IF NOT EXISTS runbooks (
        slug TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        service TEXT NOT NULL,
        content TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY(service) REFERENCES services(name)
    );
    CREATE TABLE IF NOT EXISTS deployments (
        id TEXT PRIMARY KEY,
        service TEXT NOT NULL,
        version TEXT NOT NULL,
        environment TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('success','failed','in_progress','rolled_back')),
        deployed_by TEXT NOT NULL,
        deployed_at TEXT NOT NULL,
        FOREIGN KEY(service) REFERENCES services(name)
    );
    CREATE INDEX IF NOT EXISTS idx_incidents_service_status ON incidents(service, status);
    CREATE INDEX IF NOT EXISTS idx_events_incident ON incident_events(incident_id);
    CREATE INDEX IF NOT EXISTS idx_deployments_service ON deployments(service, deployed_at);
    CREATE INDEX IF NOT EXISTS idx_runbooks_service ON runbooks(service);
    """
    )
    conn.commit()


def _upsert(cur, table, pk, cols, rows):
    sets = ",".join(f"{c}=excluded.{c}" for c in cols if c != pk)
    cur.executemany(
        f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))}) "
        f"ON CONFLICT({pk}) DO UPDATE SET {sets}",
        rows,
    )


def write_runbook_files(runbooks, directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for slug, title, service, content, _ in runbooks:
        text = f"---\ntitle: {title}\nservice: {service}\n---\n{content}\n"
        (directory / f"{slug}.md").write_text(text, encoding="utf-8")


def seed_data(conn: sqlite3.Connection, runbooks_dir: Path | None = None) -> None:
    cur = conn.cursor()
    cur.execute("PRAGMA foreign_keys=ON;")
    now = datetime.now(timezone.utc)

    def t(**kw):
        return (now - timedelta(**kw)).strftime(FMT)

    services = [
        ("gateway", "API Gateway", "healthy", "v2.14.0", t(minutes=5)),
        ("billing", "Billing & Payment Service", "degraded", "v1.8.2", t(minutes=12)),
        ("search", "Search & Indexing Engine", "healthy", "v3.1.0", t(minutes=2)),
        ("auth", "Authentication & Identity", "healthy", "v2.4.1", t(hours=1)),
        # v0.9.5 deploy FAILED, so the running version is still v0.9.4
        ("ingest", "Telemetry Data Ingest", "critical", "v0.9.4", t(minutes=1)),
    ]
    _upsert(cur, "services", "name", ["name", "display_name", "status", "version", "last_updated"], services)

    incidents = [
        ("INC-1001", "idem-key-001", "ingest", "High Memory Utilization & Consumer Lag", "P1", "investigating",
         "Telemetry ingestion queue buffer overflow detected. Processing latency exceeded threshold (5000ms).",
         t(hours=2), t(minutes=15)),
        ("INC-1002", "idem-key-002", "billing", "Stripe Webhook Processing Delays", "P2", "open",
         "Intermittent 504 timeouts when processing subscription renewal webhooks.", t(minutes=45), t(minutes=45)),
        ("INC-0998", "idem-key-003", "auth", "Token Validation Rate Limit Breach", "P3", "resolved",
         "Spike in OAuth token validation traffic caused minor throttling on auth-service worker nodes.",
         t(days=1), t(hours=18)),
        ("INC-0997", "idem-key-004", "search", "Index Replication Lag on Shard 3", "P3", "resolved",
         "Replica shard 3 fell 40s behind primary after a reindex job; queries served slightly stale results.",
         t(days=3), t(days=2, hours=20)),
        ("INC-0996", "idem-key-005", "gateway", "TLS Certificate Nearing Expiry Warning", "P4", "resolved",
         "Edge certificate had 6 days left; auto-renewal job had silently failed. Renewed manually.",
         t(days=6), t(days=5)),
    ]
    _upsert(cur, "incidents", "id",
            ["id", "idempotency_key", "service", "title", "severity", "status", "description", "created_at", "updated_at"],
            incidents)

    # Audit events: reseeding replaces events of seeded incidents (no duplicates)
    ids = [i[0] for i in incidents]
    cur.execute(f"DELETE FROM incident_events WHERE incident_id IN ({','.join('?' * len(ids))})", ids)
    events = [
        ("INC-1001", "CREATED", {"severity": "P1", "source": "PrometheusAlert"}, t(hours=2)),
        ("INC-1001", "STATUS_CHANGE", {"from": "open", "to": "investigating", "actor": "ops-bot"}, t(hours=1, minutes=45)),
        ("INC-1002", "CREATED", {"severity": "P2", "source": "ManualTrigger"}, t(minutes=45)),
        ("INC-0998", "CREATED", {"severity": "P3", "source": "PrometheusAlert"}, t(days=1)),
        ("INC-0998", "STATUS_CHANGE", {"from": "mitigated", "to": "resolved", "actor": "engineer@company.com"}, t(hours=18)),
        ("INC-0997", "CREATED", {"severity": "P3", "source": "PrometheusAlert"}, t(days=3)),
        ("INC-0997", "STATUS_CHANGE", {"from": "mitigated", "to": "resolved", "actor": "engineer@company.com"}, t(days=2, hours=20)),
        ("INC-0996", "CREATED", {"severity": "P4", "source": "CertMonitor"}, t(days=6)),
        ("INC-0996", "STATUS_CHANGE", {"from": "investigating", "to": "resolved", "actor": "engineer@company.com"}, t(days=5)),
    ]
    cur.executemany(
        "INSERT INTO incident_events (incident_id, action, payload, timestamp) VALUES (?,?,?,?)",
        [(i, a, json.dumps(p), ts) for i, a, p, ts in events],
    )

    runbooks = [
        ("ingest-queue-overflow", "Handling Telemetry Ingest Queue Overflow", "ingest",
         "# Runbook: Ingest Queue Overflow\n\n1. Check Kafka/RabbitMQ consumer lag.\n2. Scale deployment pods from 3 to 10 using `kubectl scale deployment/ingest-worker --replicas=10`.\n3. Verify memory usage normalizes below 80%.",
         t(days=5)),
        ("billing-gateway-timeout", "Debugging Billing Gateway Timeout Errors", "billing",
         "# Runbook: Billing Gateway Timeout\n\n1. Inspect upstream Stripe API status page.\n2. Verify circuit breaker state in `billing` service dashboard.\n3. Retry failed webhook events via administrative CLI.",
         t(days=12)),
        ("auth-token-throttling", "Auth Token Throttling Mitigation", "auth",
         "# Runbook: Auth Token Throttling\n\n1. Check Redis cache hit ratio for active sessions.\n2. Increase token cache TTL if backend database load is high.\n3. Flush expired token keys if memory usage is maxed out.",
         t(days=20)),
        ("gateway-5xx-spike", "Investigating Gateway 5xx Spikes", "gateway",
         "# Runbook: Gateway 5xx Spike\n\n1. Check upstream health with `curl -s http://gateway.internal/healthz`.\n2. Inspect recent deployments and roll back if the spike started after one.\n3. Verify TLS certificate validity and rate-limit configuration.",
         t(days=9)),
        ("search-index-lag", "Resolving Search Index Replication Lag", "search",
         "# Runbook: Search Index Lag\n\n1. Check replica lag per shard in the search dashboard.\n2. Pause bulk reindex jobs with `searchctl reindex pause`.\n3. Restart lagging replicas one at a time and verify catch-up.",
         t(days=15)),
    ]
    _upsert(cur, "runbooks", "slug", ["slug", "title", "service", "content", "updated_at"], runbooks)

    deployments = [
        ("DEP-501", "ingest", "v0.9.5", "production", "failed", "ci-cd-bot", t(hours=2, minutes=10)),
        ("DEP-500", "billing", "v1.8.2", "production", "success", "dev-alice", t(days=1)),
        ("DEP-499", "gateway", "v2.14.0", "production", "success", "dev-bob", t(days=3)),
        ("DEP-498", "search", "v3.1.0", "production", "success", "ci-cd-bot", t(days=4)),
        ("DEP-497", "ingest", "v0.9.4", "production", "success", "ci-cd-bot", t(days=6)),
        ("DEP-496", "auth", "v2.4.1", "production", "success", "dev-carol", t(days=8)),
    ]
    _upsert(cur, "deployments", "id",
            ["id", "service", "version", "environment", "status", "deployed_by", "deployed_at"], deployments)
    conn.commit()

    if runbooks_dir is not None:
        write_runbook_files(runbooks, runbooks_dir)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="delete the existing database first")
    args = ap.parse_args()
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    if args.reset:
        for suffix in ("", "-wal", "-shm"):
            Path(str(DB_PATH) + suffix).unlink(missing_ok=True)
    conn = sqlite3.connect(DB_PATH)
    try:
        init_db(conn)
        seed_data(conn, RUNBOOKS_DIR)
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
    finally:
        conn.close()
    print(f"Seeded database: {DB_PATH} (journal_mode={mode})")
    print(f"Runbook files:   {RUNBOOKS_DIR}")


if __name__ == "__main__":
    main()
