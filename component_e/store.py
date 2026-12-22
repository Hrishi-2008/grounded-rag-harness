import hashlib
import json
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from uuid import uuid4

from .contracts import (
    Config,
    Context,
    HarnessError,
    Identity,
    Outcome,
    Request,
    Run,
    Stage,
)


def now_ms() -> int:
    return time.time_ns() // 1_000_000


class Store:
    def __init__(self, config: Config, clock: Callable[[], int] = now_ms):
        self.config = config
        self.clock = clock
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS runs(
                id TEXT PRIMARY KEY, trace TEXT UNIQUE, deadline INTEGER,
                tenant TEXT, user TEXT, key TEXT, fingerprint TEXT,
                UNIQUE(tenant,user,key))""")
            db.execute("""CREATE TABLE IF NOT EXISTS events(
                id TEXT REFERENCES runs(id), version INTEGER, operation TEXT,
                stage TEXT, outcome TEXT, PRIMARY KEY(id,version), UNIQUE(id,operation))""")

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.config.database)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            yield db

    def history(self, run_id: str) -> list[Run]:
        with self._transaction() as db:
            return self._history(db, run_id)

    @staticmethod
    def _history(db: sqlite3.Connection, run_id: str) -> list[Run]:
        rows = db.execute(
            """SELECT id,trace,deadline,stage,version,outcome
            FROM runs JOIN events USING(id) WHERE id=? ORDER BY version""",
            (run_id,),
        )
        return [
            Run(i, t, d, Stage(s), v, Outcome(o) if o else None)
            for i, t, d, s, v, o in rows
        ]

    def admit(self, identity: Identity, request: Request) -> tuple[Context, bool]:
        if not isinstance(identity, Identity) or not isinstance(request, Request):
            raise HarnessError("INVALID_INPUT")
        payload = json.dumps(
            [request.query, request.expires_ms, sorted(identity.subjects)]
        )
        fingerprint = hashlib.sha256(payload.encode()).hexdigest()
        scope = (identity.tenant_id, identity.user_id, request.key)
        with self._transaction() as db:
            now = self.clock()
            deadline = now + self.config.timeout_ms
            if request.expires_ms is not None:
                deadline = min(deadline, request.expires_ms)
            if deadline <= now:
                raise HarnessError("EXPIRED")
            row = db.execute(
                "SELECT id,fingerprint FROM runs WHERE tenant=? AND user=? AND key=?",
                scope,
            ).fetchone()
            if row:
                if row[1] != fingerprint:
                    raise HarnessError("IDEMPOTENCY_CONFLICT")
                return Context(identity, request, self._history(db, row[0])[-1]), False
            run = Run(uuid4().hex, uuid4().hex, deadline)
            db.execute(
                "INSERT INTO runs VALUES(?,?,?,?,?,?,?)",
                (run.run_id, run.trace_id, deadline, *scope, fingerprint),
            )
            db.execute(
                "INSERT INTO events VALUES(?,0,'admit',?,NULL)", (run.run_id, run.stage)
            )
            return Context(identity, request, run), True
