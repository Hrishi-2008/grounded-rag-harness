import hashlib
import json
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict
from pathlib import Path
from threading import Lock
from uuid import uuid4
from weakref import WeakValueDictionary

from .budget import Entry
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
from .controls import Policy
from .publication import PublishableResponse, build, revalidate
from .rails import DEFAULT_RAILS, Rails
from .sources import Citation, Resolver


def fingerprint_for(identity: Identity, request: Request) -> str:
    payload = json.dumps([request.query, request.expires_ms, sorted(identity.subjects)])
    return hashlib.sha256(payload.encode()).hexdigest()


def now_ms() -> int:
    return time.time_ns() // 1_000_000


# SQLite permits one writer. Queue local connections before competing for its file lock.
_locks: WeakValueDictionary[Path, Lock] = WeakValueDictionary()
_registry_lock = Lock()


class Store:
    def __init__(
        self,
        config: Config,
        clock: Callable[[], int] = now_ms,
        *,
        lookup: Resolver | None = None,
        rails: Rails = DEFAULT_RAILS,
        policy: Policy | None = None,
    ):
        self.lookup = lookup
        self.rails = rails
        self.policy = policy or Policy()
        self.config = config
        with _registry_lock:
            self._writer = _locks.setdefault(config.database.resolve(), Lock())
        self.clock = clock
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS runs(
                id TEXT PRIMARY KEY, trace TEXT UNIQUE, deadline INTEGER,
                tenant TEXT, user TEXT, key TEXT, fingerprint TEXT,
                UNIQUE(tenant,user,key))""")
            db.execute("""CREATE TABLE IF NOT EXISTS events(
                id TEXT REFERENCES runs(id), version INTEGER, operation TEXT,
                stage TEXT, outcome TEXT, PRIMARY KEY(id,version), UNIQUE(id,operation))""")

            db.execute("""CREATE TABLE IF NOT EXISTS responses(
                id TEXT PRIMARY KEY REFERENCES runs(id), receipt TEXT UNIQUE, body TEXT NOT NULL)""")

            db.execute("""CREATE TABLE IF NOT EXISTS seals(
                id TEXT PRIMARY KEY REFERENCES responses(id), digest TEXT NOT NULL)""")

            db.execute("""CREATE TABLE IF NOT EXISTS reservations(
                id TEXT REFERENCES runs(id), operation TEXT, state TEXT, details TEXT,
                PRIMARY KEY(id,operation))""")

    def account(self, run_id: str, key: str, entry: Entry) -> None:
        state = (
            "released"
            if entry.released
            else "committed"
            if entry.actual
            else "reserved"
        )
        with self._transaction() as db:
            if self._history(db, run_id)[-1].outcome:
                raise HarnessError("RUN_CLOSED")
            db.execute(
                """INSERT INTO reservations VALUES(?,?,?,?)
                ON CONFLICT(id,operation) DO UPDATE SET state=excluded.state,details=excluded.details""",
                (run_id, key, state, json.dumps(asdict(entry))),
            )

    def recover(self) -> None:
        """Fence expired runs without redispatching external work."""
        with self._transaction() as db:
            ids = [
                row[0]
                for row in db.execute(
                    """SELECT id FROM runs WHERE deadline<=?
              AND NOT EXISTS(SELECT 1 FROM events WHERE events.id=runs.id AND stage='FINALIZING')""",
                    (self.clock(),),
                )
            ]
        for run_id in ids:
            run = self.history(run_id)[-1]
            try:
                if not run.outcome:
                    run = self.advance(run, Stage.TERMINAL, "recover", Outcome.FAILED)
                if run.stage == Stage.TERMINAL:
                    self.advance(run, Stage.FINALIZING, "finalize")
            except HarnessError:
                if not self.history(run_id)[-1].outcome:
                    raise

    def committed(self, identity: Identity, request: Request, run_id: str) -> str:
        with closing(sqlite3.connect(self.config.database)) as db:
            row = db.execute(
                """SELECT body,digest FROM responses JOIN runs USING(id) LEFT JOIN seals USING(id)
                WHERE id=? AND tenant=? AND user=? AND key=? AND fingerprint=?""",
                (
                    run_id,
                    identity.tenant_id,
                    identity.user_id,
                    request.key,
                    fingerprint_for(identity, request),
                ),
            ).fetchone()
        if not row:
            raise HarnessError("UNAVAILABLE")
        body = str(row[0])
        payload = json.loads(body)
        if row[1] != hashlib.sha256(body.encode()).hexdigest():
            raise HarnessError("UNAVAILABLE")
        if payload["schema_version"] != 2 and payload["answer_segments"]:
            raise HarnessError("UNAVAILABLE")
        if payload["schema_version"] == 2:
            refs = tuple(Citation.read(item) for item in payload["sources"])
            expiry = revalidate(identity, refs, self.lookup, self.rails, self.policy)
            for segment in payload["answer_segments"]:
                (
                    self.rails.quotation
                    if segment.get("quotation")
                    else self.rails.check
                )(segment["text"])
            if time.time() >= expiry:
                raise HarnessError("AUTHORIZATION_EXPIRED")
        if request.expires_ms is not None and self.clock() >= request.expires_ms:
            raise HarnessError("EXPIRED")
        return body

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._writer, closing(sqlite3.connect(self.config.database)) as db, db:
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
        fingerprint = fingerprint_for(identity, request)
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
            total, active, personal = db.execute(
                """SELECT COUNT(*),COUNT(CASE WHEN tenant=? THEN 1 END),
                COUNT(CASE WHEN tenant=? AND user=? THEN 1 END)
                FROM runs WHERE deadline>? AND NOT EXISTS
                (SELECT 1 FROM events WHERE events.id=runs.id AND stage='TERMINAL')""",
                (identity.tenant_id, identity.tenant_id, identity.user_id, now),
            ).fetchone()
            if total >= self.config.global_limit:
                raise HarnessError("GLOBAL_QUOTA")
            if personal >= self.config.user_limit:
                raise HarnessError("USER_QUOTA")
            if active >= self.config.tenant_limit:
                raise HarnessError("TENANT_QUOTA")
            run = Run(uuid4().hex, uuid4().hex, deadline)
            db.execute(
                "INSERT INTO runs VALUES(?,?,?,?,?,?,?)",
                (run.run_id, run.trace_id, deadline, *scope, fingerprint),
            )
            db.execute(
                "INSERT INTO events VALUES(?,0,'admit',?,NULL)", (run.run_id, run.stage)
            )
            return Context(identity, request, run), True

    def advance(
        self,
        run: Run,
        target: Stage,
        operation: str,
        outcome: Outcome | None = None,
        *,
        response: PublishableResponse | None = None,
        context: Context | None = None,
    ) -> Run:
        """Serialize version checks and event insertion across local workers."""
        if (
            not isinstance(operation, str)
            or not operation.strip()
            or operation == "admit"
        ):
            raise HarnessError("INVALID_OPERATION")
        if not isinstance(target, Stage) or (
            outcome is not None and not isinstance(outcome, Outcome)
        ):
            raise HarnessError("INVALID_TRANSITION")
        expiry = float("inf")
        if (
            response is not None
            and type(response) is PublishableResponse
            and response.envelope.schema_version == 2
        ):
            if context is None:
                raise HarnessError("INVALID_CONTEXT")
            verified_body = response.serialize(run, outcome or Outcome.FAILED)
            expiry = revalidate(
                context.identity,
                response.envelope.sources,
                self.lookup,
                self.rails,
                self.policy,
            )
        with self._transaction() as db:
            history = self._history(db, run.run_id)
            if (
                not history
                or run.version < 0
                or run.version >= len(history)
                or history[run.version] != run
            ):
                raise HarnessError("INVALID_SNAPSHOT")
            event = db.execute(
                "SELECT version FROM events WHERE id=? AND operation=?",
                (run.run_id, operation),
            ).fetchone()
            result = run.outcome if target is Stage.FINALIZING else outcome
            if target is not Stage.TERMINAL and outcome is not None:
                raise HarnessError("INVALID_OUTCOME")
            if event:
                previous = history[int(event[0])]
                if (
                    previous.version != run.version + 1
                    or previous.stage != target
                    or previous.outcome != result
                ):
                    raise HarnessError("OPERATION_CONFLICT")
                return previous
            if history[-1] != run:
                raise HarnessError("STALE_VERSION")
            if (
                outcome in (Outcome.VERIFIED, Outcome.PARTIAL)
                or target not in (Stage.TERMINAL, Stage.FINALIZING)
            ) and self.clock() >= run.deadline_ms:
                raise HarnessError("EXPIRED")
            if target is Stage.TERMINAL:
                if (
                    run.outcome
                    or not outcome
                    or (
                        outcome in (Outcome.VERIFIED, Outcome.PARTIAL)
                        and run.stage is not Stage.COMMITTING
                    )
                ):
                    raise HarnessError("INVALID_OUTCOME")
                if response is None:
                    response = PublishableResponse(build(run, outcome))
                if type(response) is not PublishableResponse:
                    raise HarnessError("INVALID_RESPONSE")
                if (
                    self.lookup is not None
                    and response.envelope.schema_version == 1
                    and outcome in (Outcome.VERIFIED, Outcome.PARTIAL)
                ):
                    raise HarnessError("FIXTURE_DISABLED")
                body = (
                    verified_body
                    if response.envelope.schema_version == 2
                    else response.serialize(run, outcome)
                )
                if response.envelope.schema_version == 2:
                    if (
                        context is None
                        or not db.execute(
                            "SELECT 1 FROM runs WHERE id=? AND tenant=? AND user=? AND fingerprint=?",
                            (
                                run.run_id,
                                context.identity.tenant_id,
                                context.identity.user_id,
                                fingerprint_for(context.identity, context.request),
                            ),
                        ).fetchone()
                    ):
                        raise HarnessError("INVALID_CONTEXT")
                    if time.time() >= expiry:
                        raise HarnessError("AUTHORIZATION_EXPIRED")
                    if context.controls:
                        context.controls.check()
                db.execute(
                    "UPDATE reservations SET state='uncertain' WHERE id=? AND state='reserved'",
                    (run.run_id,),
                )
                db.execute(
                    "INSERT INTO responses VALUES(?,?,?)",
                    (run.run_id, response.envelope.receipt_id, body),
                )
                db.execute(
                    "INSERT INTO seals VALUES(?,?)",
                    (run.run_id, hashlib.sha256(body.encode()).hexdigest()),
                )
            elif NEXT.get(run.stage) != target and (run.stage, target) not in {
                (Stage.ASSESSING, Stage.REFINING),
                (Stage.REFINING, Stage.RETRIEVING),
                (Stage.VERIFYING, Stage.CORRECTING),
                (Stage.CORRECTING, Stage.VERIFYING),
            }:
                raise HarnessError("INVALID_TRANSITION")
            db.execute(
                "INSERT INTO events VALUES(?,?,?,?,?)",
                (run.run_id, run.version + 1, operation, target, result),
            )
            return Run(
                run.run_id,
                run.trace_id,
                run.deadline_ms,
                target,
                run.version + 1,
                result,
            )


NEXT = {
    Stage.ADMITTED: Stage.RETRIEVING,
    Stage.RETRIEVING: Stage.ASSESSING,
    Stage.ASSESSING: Stage.EVIDENCE_READY,
    Stage.EVIDENCE_READY: Stage.ROUTING,
    Stage.ROUTING: Stage.GENERATING,
    Stage.GENERATING: Stage.VERIFYING,
    Stage.VERIFYING: Stage.OUTPUT_CHECK,
    Stage.OUTPUT_CHECK: Stage.COMMITTING,
    Stage.TERMINAL: Stage.FINALIZING,
}
