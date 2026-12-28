from time import monotonic

from .runtime import Production, Runtime

"""Private HTTP entrypoint. Bind only behind an authenticated platform in production."""

import json
import os
import signal
import sqlite3
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from .contracts import Config, HarnessError, Identity, Request
from .controller import execute
from .store import Store
from .synthetic import MockC, MockD, lookup


class Application(Protocol):
    def ready(self) -> bool: ...
    def answer(self, query: str, key: str) -> str: ...


class Demo:
    def __init__(self, path: Path):
        self.store = Store(Config(path), lookup=lookup)
        self.store.recover()

    def ready(self) -> bool:
        with self.store._transaction() as db:
            return db.execute("SELECT 1 FROM runs LIMIT 1").fetchall() is not None

    def answer(self, query: str, key: str) -> str:
        user = Identity("demo", "demo", frozenset({"staff"}))
        request = Request(key, query)
        run = execute(self.store, user, request, MockC(), MockD())
        return self.store.committed(user, request, run.run_id)


class Handler(BaseHTTPRequestHandler):
    app: Application | Production
    timeout = 5

    def log_message(self, format: str, *args: object) -> None:
        pass

    def reply(self, status: int, body: str = "{}") -> None:
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path == "/health":
            self.reply(200)
        elif self.path == "/ready":
            try:
                self.reply(200 if self.app.ready() else 503)
            except sqlite3.Error:
                self.reply(503)
        else:
            self.reply(404)

    def do_POST(self) -> None:
        if self.path != "/query":
            self.reply(404)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 16384 or self.headers.get("Transfer-Encoding"):
                raise ValueError
            payload = json.loads(self.rfile.read(size))
            key = self.headers.get("Idempotency-Key", uuid4().hex)
            if (
                not isinstance(payload, dict)
                or set(payload) != {"query"}
                or len(key) > 128
            ):
                raise ValueError
            if isinstance(self.app, Production):
                tokens = self.headers.get_all("Authorization", [])
                if len(tokens) != 1:
                    raise HarnessError("UNAUTHENTICATED")
                self.app.deliver(
                    tokens[0], payload["query"], key, lambda body: self.reply(200, body)
                )
                return
            body = self.app.answer(payload["query"], key)
        except HarnessError as exc:
            self.reply(
                {
                    "UNAUTHENTICATED": 401,
                    "DENIED": 403,
                    "IDEMPOTENCY_CONFLICT": 409,
                    "INVALID_INPUT": 400,
                    "REQUEST_TOO_LARGE": 413,
                }.get(exc.code, 503)
            )
            return
        except (ValueError, RecursionError):
            self.reply(400)
            return
        except Exception:  # noqa: BLE001 - suppress adapter details at HTTP boundary
            self.reply(503)
            return
        self.reply(200, body)


def handler_for(app: Application | Production) -> type[Handler]:
    class BoundHandler(Handler):
        pass

    BoundHandler.app = app
    return BoundHandler


def main(production: Production | None = None) -> None:
    mode = os.environ.get("COMPONENT_E_MODE")
    path = Path(os.environ["COMPONENT_E_DB"])
    app: Demo | Runtime | Production
    if mode == "production" and isinstance(production, Production):
        app = production
    elif mode == "demo":
        app = Demo(path)
    elif mode == "synthetic-live":
        app = Runtime(
            path, Path(os.environ["NLI_ROOT"]), Path(os.environ["GEMINI_KEY_FILE"])
        )
    else:
        raise SystemExit(
            "Select demo, synthetic-live or inject production dependencies"
        )
    maintenance = monotonic()
    with HTTPServer(
        (os.environ.get("COMPONENT_E_BIND", "127.0.0.1"), 8080), handler_for(app)
    ) as server:
        server.timeout = 0.5
        stopping = False

        def stop(signum: int, frame: object) -> None:
            nonlocal stopping
            stopping = True

        signal.signal(signal.SIGTERM, stop)
        while not stopping:
            server.handle_request()
            if monotonic() - maintenance >= 30:
                app.store.recover()
                maintenance = monotonic()


if __name__ == "__main__":
    main()
