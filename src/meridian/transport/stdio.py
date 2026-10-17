"""Stdio runner. fd 1 is reserved exclusively for JSON-RPC; everything else goes to stderr."""
import asyncio
import os
import sys

import anyio
from mcp.server.stdio import stdio_server

from meridian.core.logger import get_logger
from meridian.mcp.server import get_server, shutdown, startup

log = get_logger(__name__)
_real_stdout = None


def install_guard():
    """Duplicate the real stdout, then point fd 1 and sys.stdout at stderr.
    Stray print() calls and C-level writes to fd 1 can no longer corrupt the protocol stream."""
    global _real_stdout
    if _real_stdout is not None:
        return _real_stdout
    sys.stdout.flush()
    _real_stdout = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    return _real_stdout


async def _serve(out) -> None:
    await startup()
    server = get_server("stdio")._mcp_server
    try:
        async with stdio_server(stdout=anyio.wrap_file(out)) as (read, write):
            await server.run(read, write, server.create_initialization_options())
    finally:
        await shutdown()


def main() -> None:
    out = install_guard()
    log.info("starting stdio transport")
    asyncio.run(_serve(out))
