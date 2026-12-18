"""`solostudio serve [--host] [--port] [--reload]` and `solostudio doctor`."""

from __future__ import annotations

import argparse
import logging
import os
import sys


def _app_factory():
    from .api.app import create_app

    return create_app()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="solostudio", description="SoloStudio: local AI short-film studio")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="run the backend (API + built web app)")
    serve.add_argument("--host", default=None)
    serve.add_argument("--port", type=int, default=None)
    serve.add_argument("--reload", action="store_true", help="restart on code changes (development)")
    serve.add_argument("--log-level", default="info")
    sub.add_parser("doctor", help="check that the models and tools SoloStudio needs are installed")
    args = parser.parse_args(argv)

    if args.command == "doctor":
        from .doctor import run

        return run()

    if args.command == "serve":
        import uvicorn

        from .config import get_settings

        if args.port:
            os.environ["SOLOSTUDIO_PORT"] = str(args.port)
        settings = get_settings()
        logging.basicConfig(
            level=args.log_level.upper(),
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
            datefmt="%H:%M:%S",
        )
        host = args.host or settings.host
        port = args.port or settings.port
        print(f"SoloStudio on http://{host}:{port}  (engine: {settings.engine}, home: {settings.projects_dir})")
        uvicorn.run(
            "solostudio.cli:_app_factory",
            factory=True,
            host=host,
            port=port,
            reload=args.reload,
            reload_dirs=[os.path.dirname(__file__)] if args.reload else None,
            log_level=args.log_level,
            access_log=False,
            # Open pages hold an event stream for as long as they live: without a limit,
            # a stopping server waits for them forever and keeps feeding them stale state.
            timeout_graceful_shutdown=3,
        )
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
