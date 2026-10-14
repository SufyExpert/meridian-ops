"""MCP resources: static + templates. All require ops:read."""
import json
from typing import Any

from meridian import __version__
from meridian.core.config import get_settings
from meridian.core.db import get_db
from meridian.core.metrics import get_metrics
from meridian.domain import diagnostics, incidents, runbooks
from meridian.domain.authz import READ, require


def _j(obj: Any) -> str:
    return json.dumps(obj, indent=2, default=str)


async def system_health() -> str:
    require(READ)
    return _j(await diagnostics.service_health())


async def system_services() -> str:
    require(READ)
    return _j(await diagnostics.list_services())


async def system_about() -> str:
    require(READ)
    return _j({"name": "meridian-ops", "version": __version__, "services": [s["name"] for s in await diagnostics.list_services()],
               "ai_enabled": get_settings().has_openai, "transports": ["stdio", "streamable-http", "sse"]})


async def db_schema() -> str:
    require(READ)
    return _j(await get_db().fetch_all(
        "SELECT type, name, sql FROM sqlite_master WHERE type IN ('table','index') AND name NOT LIKE 'sqlite_%' ORDER BY type, name"))


async def incidents_open() -> str:
    require(READ)
    return _j(await incidents.list_open())


async def system_metrics(service: str) -> str:
    require(READ)
    return _j({"service": service, "samples": get_metrics().samples(service)})


async def incident_by_id(id: str) -> str:  # noqa: A002 (matches the {id} placeholder)
    require(READ)
    return _j(await incidents.get_incident(id, include_events=True))


async def runbook_by_slug(slug: str) -> str:
    require(READ)
    rb = await runbooks.get_runbook(slug)
    return _j({**rb, "dry_run_plan": runbooks.plan_steps(rb["content"])})


async def deployments_by_service(service: str) -> str:
    require(READ)
    await diagnostics.get_service(service)
    return _j(await diagnostics.recent_deployments(service, 20))


def register(mcp) -> None:
    def r(uri, fn, name, desc):
        mcp.resource(uri, name=name, description=desc, mime_type="application/json")(fn)

    r("system://health", system_health, "health", "Health of all services")
    r("system://services", system_services, "services", "Service catalogue")
    r("system://about", system_about, "about", "Server info")
    r("db://schema", db_schema, "schema", "SQLite schema")
    r("db://incidents/open", incidents_open, "open_incidents", "Unresolved incidents")
    r("system://metrics/{service}", system_metrics, "metrics", "Ring-buffer metric samples (120)")
    r("db://incidents/{id}", incident_by_id, "incident", "Incident with audit events")
    r("db://runbooks/{slug}", runbook_by_slug, "runbook", "Runbook + dry-run plan")
    r("db://deployments/{service}", deployments_by_service, "deployments", "Recent deployments")
