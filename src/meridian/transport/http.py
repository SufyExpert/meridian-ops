"""Starlette app: Streamable HTTP (/mcp) + legacy SSE (/sse, /messages/) with auth, host/origin and rate limits."""
import hashlib
import hmac
import json
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse
from starlette.routing import Route

from meridian.core.config import get_settings
from meridian.core.logger import get_logger
from meridian.mcp.server import get_server, shutdown, startup

log = get_logger(__name__)


async def _reject(send, status: int, message: str, headers=()) -> None:
    body = json.dumps({"error": message}).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()), *headers]})
    await send({"type": "http.response.body", "body": body})


class HostOriginMiddleware:
    def __init__(self, app, allowed_hosts: list[str], allowed_origins: list[str]):
        self.app, self.hosts, self.origins = app, set(allowed_hosts), set(allowed_origins)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        h = dict(scope["headers"])
        raw = h.get(b"host", b"").decode()
        host = raw.split("]")[0] + "]" if raw.startswith("[") else raw.split(":")[0]
        if "*" not in self.hosts and host not in self.hosts:
            return await _reject(send, 421, "Host not allowed")
        origin = h.get(b"origin", b"").decode()
        if origin and "*" not in self.origins and origin not in self.origins:
            return await _reject(send, 403, "Origin not allowed")
        await self.app(scope, receive, send)


class RateLimitMiddleware:
    def __init__(self, app, per_minute: int):
        self.app, self.limit = app, per_minute
        self.hits: dict[str, deque] = defaultdict(deque)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == "/healthz":
            return await self.app(scope, receive, send)
        key = (scope.get("client") or ("unknown",))[0]
        now = time.monotonic()
        q = self.hits[key]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= self.limit:
            return await _reject(send, 429, "Rate limit exceeded", [(b"retry-after", b"60")])
        q.append(now)
        if len(self.hits) > 10_000:  # bound memory
            self.hits = defaultdict(deque, {k: v for k, v in self.hits.items() if v})
        await self.app(scope, receive, send)


class BearerAuthMiddleware:
    def __init__(self, app, tokens: list[tuple[bytes, str, frozenset]]):
        self.app, self.tokens = app, tokens

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == "/healthz" or scope["method"] == "OPTIONS":
            return await self.app(scope, receive, send)
        auth = dict(scope["headers"]).get(b"authorization", b"")
        presented = auth[7:].strip() if auth[:7].lower() == b"bearer " else b""
        match = None
        for token, name, scopes in self.tokens:  # constant-time compare against every token
            if presented and hmac.compare_digest(presented, token):
                match = (name, scopes)
        if match is None:
            log.warning("auth failed: %s %s", scope["method"], scope["path"])
            return await _reject(send, 401, "Invalid or missing bearer token", [(b"www-authenticate", b"Bearer")])
        scope["meridian_principal"] = f"{match[0]}:{hashlib.sha256(presented).hexdigest()[:8]}"
        scope["meridian_scopes"] = match[1]
        await self.app(scope, receive, send)


async def healthz(_request):
    return JSONResponse({"status": "ok"})


def create_app() -> Starlette:
    s = get_settings()
    tokens = s.token_table()
    if not tokens:
        raise RuntimeError("Remote mode needs at least one of MERIDIAN_READ_TOKEN / MERIDIAN_WRITE_TOKEN / MERIDIAN_ADMIN_TOKEN in .env")
    mcp = get_server("remote")
    http_app, sse_app = mcp.streamable_http_app(), mcp.sse_app()  # must build http app before session_manager is used

    @asynccontextmanager
    async def lifespan(_app):
        await startup()
        try:
            async with mcp.session_manager.run():
                yield
        finally:
            await shutdown()

    middleware = [Middleware(HostOriginMiddleware, allowed_hosts=s.allowed_hosts, allowed_origins=s.allowed_origins)]
    if s.allowed_origins:
        middleware.append(Middleware(CORSMiddleware, allow_origins=s.allowed_origins, allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
                                     allow_headers=["*"], expose_headers=["mcp-session-id"]))
    middleware += [Middleware(RateLimitMiddleware, per_minute=s.meridian_rate_limit_per_minute),
                   Middleware(BearerAuthMiddleware, tokens=tokens)]
    routes = [Route("/healthz", healthz), *http_app.routes, *sse_app.routes]
    return Starlette(routes=routes, middleware=middleware, lifespan=lifespan)
