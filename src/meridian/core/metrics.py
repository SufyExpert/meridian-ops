"""Simulated metrics held in per-service ring buffers (deque maxlen=120)."""
import asyncio
import random
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone

from meridian.core.errors import NotFoundError
from meridian.core.logger import get_logger

log = get_logger(__name__)
SERVICES = ("gateway", "billing", "search", "auth", "ingest")
FIELDS = ("cpu_pct", "memory_pct", "p95_latency_ms", "error_rate_pct", "rps")

# (mean, stddev) per field. billing = degraded profile, ingest = critical profile.
PROFILES = {
    "gateway": {"cpu_pct": (35, 6), "memory_pct": (52, 3), "p95_latency_ms": (120, 15), "error_rate_pct": (0.2, 0.1), "rps": (950, 60)},
    "billing": {"cpu_pct": (62, 7), "memory_pct": (68, 4), "p95_latency_ms": (1850, 200), "error_rate_pct": (7.2, 1.2), "rps": (310, 30)},
    "search": {"cpu_pct": (48, 6), "memory_pct": (61, 3), "p95_latency_ms": (210, 25), "error_rate_pct": (0.3, 0.1), "rps": (620, 50)},
    "auth": {"cpu_pct": (30, 5), "memory_pct": (44, 3), "p95_latency_ms": (85, 10), "error_rate_pct": (0.1, 0.05), "rps": (780, 55)},
    "ingest": {"cpu_pct": (88, 4), "memory_pct": (91, 2.5), "p95_latency_ms": (5200, 400), "error_rate_pct": (4.5, 1.0), "rps": (3200, 200)},
}


class MetricsSimulator:
    def __init__(self, interval: float = 5.0, size: int = 120, seed: int | None = None):
        self.interval = interval
        self._rng = random.Random(seed)
        self._buffers = {s: deque(maxlen=size) for s in SERVICES}
        now = datetime.now(timezone.utc)
        for i in range(size):  # pre-fill so data exists immediately
            ts = now - timedelta(seconds=interval * (size - 1 - i))
            for s in SERVICES:
                self._buffers[s].append(self._sample(s, ts))

    def _sample(self, service: str, ts: datetime) -> dict:
        out = {"ts": ts.strftime("%Y-%m-%dT%H:%M:%SZ")}
        for f, (mean, sd) in PROFILES[service].items():
            v = self._rng.gauss(mean, sd)
            hi = 100.0 if f.endswith("_pct") else float("inf")
            out[f] = round(max(0.0, min(hi, v)), 2)
        return out

    def _buf(self, service: str) -> deque:
        if service not in self._buffers:
            raise NotFoundError(f"Unknown service '{service}'. Valid: {', '.join(SERVICES)}")
        return self._buffers[service]

    def tick(self) -> None:
        now = datetime.now(timezone.utc)
        for s in SERVICES:
            self._buffers[s].append(self._sample(s, now))

    def samples(self, service: str) -> list[dict]:
        return list(self._buf(service))

    def average(self, service: str, n: int = 5) -> dict:
        recent = list(self._buf(service))[-n:]
        return {f: round(sum(x[f] for x in recent) / len(recent), 2) for f in FIELDS}

    async def run(self, on_tick: Callable[[], Awaitable[None]] | None = None) -> None:
        while True:
            await asyncio.sleep(self.interval)
            self.tick()
            if on_tick:
                try:
                    await on_tick()
                except Exception:
                    log.exception("metrics on_tick failed")


_metrics: MetricsSimulator | None = None


def init_metrics(interval: float = 5.0) -> MetricsSimulator:
    global _metrics
    _metrics = MetricsSimulator(interval=interval)
    return _metrics


def get_metrics() -> MetricsSimulator:
    if _metrics is None:
        raise RuntimeError("Metrics not initialised (startup() not called)")
    return _metrics
