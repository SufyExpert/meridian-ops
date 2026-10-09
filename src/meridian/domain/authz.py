"""Scope checking. The MCP layer registers a provider that resolves the caller."""
import contextlib
import contextvars
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from meridian.core.errors import AuthorizationError

READ, WRITE, ADMIN = "ops:read", "ops:write", "ops:admin"
_IMPLIES = {ADMIN: {ADMIN, WRITE, READ}, WRITE: {WRITE, READ}, READ: {READ}}


@dataclass(frozen=True)
class Principal:
    name: str
    scopes: frozenset


def expand(scopes) -> frozenset:
    out: set = set()
    for s in scopes:
        out |= _IMPLIES.get(s, {s})
    return frozenset(out)


_provider: Callable[[], Principal] | None = None
_override: contextvars.ContextVar[Principal | None] = contextvars.ContextVar("meridian_override", default=None)


def set_provider(fn: Callable[[], Principal]) -> None:
    global _provider
    _provider = fn


def current_principal() -> Principal:
    o = _override.get()
    if o is not None:
        return o
    if _provider is None:
        return Principal("anonymous", frozenset())  # fail closed
    return _provider()


def actor() -> str:
    return current_principal().name


def require(scope: str) -> None:
    p = current_principal()
    if scope not in p.scopes:
        raise AuthorizationError(f"Missing required scope '{scope}' (caller '{p.name}')")


@contextlib.contextmanager
def scopes_override(*scopes: str, name: str = "test") -> Iterator[None]:
    token = _override.set(Principal(name, expand(scopes)))
    try:
        yield
    finally:
        _override.reset(token)
