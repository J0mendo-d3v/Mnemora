"""Bind-first process entrypoint for the backend (`python -m mnemora.serve`)."""

from __future__ import annotations

import argparse
import errno
import socket
import sys
from collections.abc import Sequence

EXIT_PORT_IN_USE = 98
_LISTEN_BACKLOG = 2048


def bind_listening_socket(host: str, port: int) -> socket.socket:
    """Bind and listen on the target address before any application work."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family=family, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((host, port))
        sock.listen(_LISTEN_BACKLOG)
    except OSError:
        sock.close()
        raise
    return sock


def main(argv: Sequence[str] | None = None) -> int:
    """Bind the port first, then build and serve the FastAPI application."""
    parser = argparse.ArgumentParser(prog="mnemora.serve")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)

    try:
        sock = bind_listening_socket(args.host, args.port)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            print(
                f"mnemora.serve: address already in use: {args.host}:{args.port}",
                file=sys.stderr,
            )
            return EXIT_PORT_IN_USE
        detail = exc.strerror or str(exc)
        print(
            f"mnemora.serve: cannot bind {args.host}:{args.port}: {detail}",
            file=sys.stderr,
        )
        return 1

    try:
        import uvicorn

        from mnemora.api import create_app

        config = uvicorn.Config(
            create_app,
            factory=True,
            host=args.host,
            port=args.port,
        )
        uvicorn.Server(config).run(sockets=[sock])
    finally:
        sock.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
