"""Service health + threshold diagnostics."""
from datetime import datetime, timezone
from typing import Any

from meridian.core.db import get_db
from meridian.core.errors import NotFoundError
from meridian.core.metrics import get_metrics
from meridian.domain import runbooks

THRESHOLDS = {  # metric: (warn_at, critical_at)
    "cpu_pct": (85, 95),
    "memory_pct": (80, 90),
    "p95_latency_ms": (500, 2000),
    "error_rate_pct": (1, 5),
}
_RANK = {"ok": 0, "warning": 1, "critical": 2}


async def list_services() -> list[dict]:
    return await get_db().fetch_all("SELECT * FROM services ORDER BY name")


async def get_service(name: str) -> dict:
    svc = await get_db().fetch_one("SELECT * FROM services WHERE name=?", (name,))
    if not svc:
        raise NotFoundError(f"Unknown service '{name}'")
    return svc


async def recent_deployments(service: str | None = None, limit: int = 5) -> list[dict]:
    if service:
        return await get_db().fetch_all(
            "SELECT * FROM deployments WHERE service=? ORDER BY deployed_at DESC LIMIT ?", (service, limit))
    return await get_db().fetch_all("SELECT * FROM deployments ORDER BY deployed_at DESC LIMIT ?", (limit,))


async def service_health(name: str | None = None) -> list[dict]:
    svcs = [await get_service(name)] if name else await list_services()
    counts = {r["service"]: r["n"] for r in await get_db().fetch_all(
        "SELECT service, COUNT(*) AS n FROM incidents WHERE status!='resolved' GROUP BY service")}
    out = []
    for s in svcs:
        out.append({**s, "open_incidents": counts.get(s["name"], 0), "metrics": get_metrics().average(s["name"])})
    return out


async def run_checks(service: str) -> dict[str, Any]:
    svc = await get_service(service)
    m = get_metrics().average(service)
    findings = []
    for key, (warn, crit) in THRESHOLDS.items():
        v = m[key]
        sev = "critical" if v >= crit else "warning" if v >= warn else "ok"
        findings.append({"check": key, "severity": sev, "value": v, "warn_at": warn, "critical_at": crit})

    deps = await recent_deployments(service, 3)
    if deps:
        st = deps[0]["status"]
        sev = {"failed": "critical", "rolled_back": "warning", "in_progress": "warning"}.get(st, "ok")
        findings.append({"check": "latest_deployment", "severity": sev, "value": f"{deps[0]['id']} {deps[0]['version']} {st}"})

    active = await get_db().fetch_all(
        "SELECT id, title, severity, status, description FROM incidents WHERE service=? AND status!='resolved'", (service,))
    if active:
        worst = "critical" if any(i["severity"] == "P1" for i in active) else "warning"
        findings.append({"check": "active_incidents", "severity": worst, "value": [i["id"] for i in active]})

    plans = []
    for rb in await runbooks.list_runbooks(service):
        full = await runbooks.get_runbook(rb["slug"])
        plans.append({"slug": rb["slug"], "title": rb["title"], "steps": runbooks.plan_steps(full["content"])})

    overall = max((f["severity"] for f in findings), key=lambda s: _RANK[s])
    return {"service": service, "db_status": svc["status"], "version": svc["version"], "overall": overall,
            "findings": findings, "metrics": m, "recent_deployments": deps, "active_incidents": active,
            "runbook_plans": plans, "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
