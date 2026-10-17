"""CLI entrypoint: python -m meridian.cli --transport stdio|remote"""
import argparse
import sys

from meridian.core.config import get_settings
from meridian.core.logger import get_logger, setup_logging


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="meridian", description="Meridian Ops MCP server")
    ap.add_argument("--transport", choices=["stdio", "remote"], default="stdio")
    ap.add_argument("--host", help="remote only (default from .env)")
    ap.add_argument("--port", type=int, help="remote only (default from .env)")
    args = ap.parse_args(argv)

    settings = get_settings()
    setup_logging(settings.meridian_log_level)
    log = get_logger("meridian.cli")
    try:
        if args.transport == "stdio":
            from meridian.transport.stdio import main as run_stdio

            run_stdio()
        else:
            import uvicorn

            from meridian.transport.http import create_app

            uvicorn.run(create_app(), host=args.host or settings.meridian_http_host,
                        port=args.port or settings.meridian_http_port, log_config=None)
    except KeyboardInterrupt:
        pass
    except RuntimeError as exc:  # config/DB problems: clean message, stderr only
        log.error("startup failed: %s", exc)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
