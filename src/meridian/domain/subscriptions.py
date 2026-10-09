"""Async pub/sub hub: resource URI -> subscribers (keyed by MCP session)."""
import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable, Hashable

from meridian.core.logger import get_logger

log = get_logger(__name__)
Callback = Callable[[str], Awaitable[None]]


class SubscriptionHub:
    def __init__(self) -> None:
        self._subs: dict[str, dict[Hashable, Callback]] = defaultdict(dict)

    def subscribe(self, uri: str, key: Hashable, cb: Callback) -> None:
        self._subs[uri][key] = cb

    def unsubscribe(self, uri: str, key: Hashable) -> None:
        self._subs.get(uri, {}).pop(key, None)

    def drop(self, key: Hashable) -> None:
        for subs in self._subs.values():
            subs.pop(key, None)

    def count(self, uri: str | None = None) -> int:
        if uri is not None:
            return len(self._subs.get(uri, {}))
        return sum(len(v) for v in self._subs.values())

    async def publish(self, uri: str) -> None:
        targets = list(self._subs.get(uri, {}).items())
        if not targets:
            return

        async def deliver(key: Hashable, cb: Callback) -> None:
            try:
                await cb(uri)
            except Exception as exc:  # dead session: drop it
                log.warning("dropping subscriber after failure (%s)", type(exc).__name__)
                self.drop(key)

        await asyncio.gather(*(deliver(k, cb) for k, cb in targets))


hub = SubscriptionHub()
