"""Central FastMCP server, app-level startup/shutdown, scope provider, subscriptions."""
import asyncio
import contextlib

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyUrl

from meridian.core.config import get_settings
from meridian.core.db import close_database, init_database
from meridian.core.logger import get_logger
from meridian.core.metrics import SERVICES, init_metrics
from meridian.domain import authz
from meridian.domain.authz import READ, Principal, expand
from meridian.domain.subscriptions import hub
from meridian.mcp import prompts, resources, tools

log = get_logger(__name__)
_servers: dict[str, FastMCP] = {}
_metrics_task: asyncio.Task | None = None


async def _on_tick() -> None:
    for s in SERVICES:
        await hub.publish(f"system://metrics/{s}")


async def startup() -> None:
    """Process-level init (NOT per MCP session). Idempotent."""
    global _metrics_task
    s = get_settings()
    await init_database(s.db_path)
    if _metrics_task is None:
        m = init_metrics(s.meridian_metrics_interval_seconds)
        _metrics_task = asyncio.create_task(m.run(_on_tick), name="metrics-ticker")
    log.info("Meridian Ops started (openai=%s)", "on" if s.has_openai else "off")


async def shutdown() -> None:
    global _metrics_task
    if _metrics_task is not None:
        _metrics_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await _metrics_task
        _metrics_task = None
    await close_database()
    log.info("Meridian Ops stopped")


def _make_provider(mcp: FastMCP, transport: str):
    def provider() -> Principal:
        req = None
        try:
            req = mcp.get_context().request_context.request
        except Exception:
            pass
        if req is not None:  # HTTP/SSE: scopes set by the auth middleware
            sc = req.scope
            scopes = sc.get("meridian_scopes")
            if scopes is not None:
                return Principal(sc.get("meridian_principal", "remote"), expand(scopes))
            return Principal("remote-unauthenticated", frozenset({READ}))
        if transport == "remote":
            return Principal("remote-unknown", frozenset({READ}))  # fail closed
        return Principal("stdio", expand(get_settings().stdio_scope_list))
    return provider


def _build(transport: str) -> FastMCP:
    mcp = FastMCP(
        name="meridian-ops",
        instructions="Operations tools for the Meridian platform: service health, incidents, diagnostics, runbooks.",
        # Host/Origin validation is handled by our own middleware in transport/http.py
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    tools.register(mcp)
    resources.register(mcp)
    prompts.register(mcp)
    authz.set_provider(_make_provider(mcp, transport))

    low = mcp._mcp_server

    @low.subscribe_resource()
    async def _subscribe(uri: AnyUrl) -> None:
        authz.require(READ)
        session = low.request_context.session

        async def notify(u: str) -> None:
            await session.send_resource_updated(AnyUrl(u))

        hub.subscribe(str(uri), id(session), notify)

    @low.unsubscribe_resource()
    async def _unsubscribe(uri: AnyUrl) -> None:
        hub.unsubscribe(str(uri), id(low.request_context.session))

    return mcp


def get_server(transport: str = "stdio") -> FastMCP:
    if transport not in _servers:
        _servers[transport] = _build(transport)
    return _servers[transport]
