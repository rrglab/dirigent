"""Durable mission authority; execution adapters never own mission state."""
import json
import math
import sqlite3
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Protocol


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def uid():
    return uuid.uuid4().hex


class Conflict(RuntimeError):
    pass


@dataclass(frozen=True)
class Engine:
    id: str
    capabilities: frozenset[str]
    model: str
    environment: str
    cost: float = 0.0

    def __post_init__(self):
        if not all((self.id, self.model, self.environment)) or not math.isfinite(self.cost) or self.cost < 0:
            raise ValueError("invalid engine configuration")


@dataclass(frozen=True)
class Dispatch:
    mission_id: str
    token: str
    engine: Engine
    objective: str
    acceptance: dict
    context: dict


class Adapter(Protocol):
    def execute(self, dispatch: Dispatch) -> dict: ...


class Verifier(Protocol):
    def verify(self, acceptance: dict, result: dict) -> dict: ...


SCHEMA = """
CREATE TABLE IF NOT EXISTS missions(
 id TEXT PRIMARY KEY, parent TEXT REFERENCES missions(id), objective TEXT NOT NULL,
 acceptance TEXT NOT NULL, requirements TEXT NOT NULL, context TEXT NOT NULL,
 state TEXT NOT NULL, token TEXT, result TEXT, evidence TEXT);
CREATE TABLE IF NOT EXISTS attempts(
 token TEXT PRIMARY KEY, mission TEXT NOT NULL REFERENCES missions(id),
 engine TEXT NOT NULL, model TEXT NOT NULL, environment TEXT NOT NULL, state TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(
 seq INTEGER PRIMARY KEY AUTOINCREMENT, mission TEXT NOT NULL REFERENCES missions(id),
 kind TEXT NOT NULL, payload TEXT NOT NULL, ts REAL NOT NULL);
CREATE TABLE IF NOT EXISTS outbox(
 token TEXT PRIMARY KEY REFERENCES attempts(token), payload TEXT NOT NULL, state TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS checkpoints(
 id TEXT PRIMARY KEY, mission TEXT NOT NULL REFERENCES missions(id), context TEXT NOT NULL);
"""


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    @contextmanager
    def tx(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.rollback()
            raise
        else:
            self.db.commit()

    def _event(self, mission, kind, payload):
        self.db.execute("INSERT INTO events(mission,kind,payload,ts) VALUES(?,?,?,?)",
                        (mission, kind, encode(payload), time.time()))

    def _row(self, mission):
        row = self.db.execute("SELECT * FROM missions WHERE id=?", (mission,)).fetchone()
        if row is None:
            raise KeyError(mission)
        return row

    def get(self, mission):
        row = dict(self._row(mission))
        for key in ("acceptance", "requirements", "context", "result", "evidence"):
            if row[key] is not None:
                row[key] = json.loads(row[key])
        return row

    def events(self, mission):
        return [dict(row) | {"payload": json.loads(row["payload"])}
                for row in self.db.execute("SELECT * FROM events WHERE mission=? ORDER BY seq", (mission,))]

    def create(self, objective, acceptance, requirements=(), context=None, parent=None):
        if not objective or not acceptance:
            raise ValueError("objective and acceptance required")
        with self.tx():
            return self._create(objective, acceptance, requirements, context, parent)

    def _create(self, objective, acceptance, requirements=(), context=None, parent=None):
        """Caller owns transaction; used to atomically link composite stages."""
        if not objective or not acceptance:
            raise ValueError("objective and acceptance required")
        mission = uid()
        if parent is not None and self._row(parent)["state"] not in ("ready", "running"):
            raise Conflict("parent must be active")
        self.db.execute("INSERT INTO missions VALUES(?,?,?,?,?,?,?,NULL,NULL,NULL)",
                        (mission, parent, objective, encode(acceptance), encode(sorted(set(requirements))),
                         encode(context or {}), "ready"))
        self._event(mission, "created", {"objective": objective, "acceptance": acceptance})
        if parent:
            self._event(parent, "delegated", {"child": mission})
        return mission

    def checkpoint(self, mission, context, token=None):
        checkpoint = uid()
        with self.tx():
            row = self._row(mission)
            if row["state"] not in ("ready", "running"):
                raise Conflict("cannot checkpoint in this state")
            if row["state"] == "running" and (token is None or token != row["token"]):
                raise Conflict("stale checkpoint")
            if row["state"] == "ready" and token is not None:
                raise Conflict("stale checkpoint")
            self.db.execute("INSERT INTO checkpoints VALUES(?,?,?)", (checkpoint, mission, encode(context)))
            self.db.execute("UPDATE missions SET context=? WHERE id=?", (encode(context), mission))
            self._event(mission, "checkpoint", {"id": checkpoint})
        return checkpoint

    def restore(self, mission, checkpoint):
        """Restore logical context only; never reverse external side effects."""
        with self.tx():
            if self._row(mission)["state"] != "ready":
                raise Conflict("restore requires ready mission")
            row = self.db.execute("SELECT context FROM checkpoints WHERE id=? AND mission=?",
                                  (checkpoint, mission)).fetchone()
            if row is None:
                raise KeyError(checkpoint)
            self.db.execute("UPDATE missions SET context=? WHERE id=?", (row["context"], mission))
            self._event(mission, "context_restored", {"checkpoint": checkpoint})

    def claim(self, mission, engines):
        with self.tx():
            row = self.get(mission)
            if row["state"] != "ready":
                raise Conflict("mission not ready")
            eligible = [e for e in engines if set(row["requirements"]) <= e.capabilities]
            if not eligible:
                raise Conflict("no eligible engine")
            engine = min(eligible, key=lambda e: (e.cost, e.id))
            token = uid()
            payload = {"mission_id": mission, "token": token, "engine": engine.id,
                       "model": engine.model, "environment": engine.environment,
                       "objective": row["objective"], "acceptance": row["acceptance"], "context": row["context"]}
            self.db.execute("INSERT INTO attempts VALUES(?,?,?,?,?,?)",
                            (token, mission, engine.id, engine.model, engine.environment, "claimed"))
            self.db.execute("INSERT INTO outbox VALUES(?,?,?)", (token, encode(payload), "pending"))
            self.db.execute("UPDATE missions SET state='running',token=? WHERE id=?", (token, mission))
            self._event(mission, "claimed", {"token": token, "engine": engine.id,
                                          "model": engine.model, "environment": engine.environment})
            return Dispatch(mission, token, engine, row["objective"], row["acceptance"], row["context"])

    def pending(self):
        return [json.loads(row["payload"]) for row in
                self.db.execute("SELECT payload FROM outbox WHERE state='pending' ORDER BY rowid")]

    def _active(self, dispatch):
        row = self._row(dispatch.mission_id)
        if row["state"] != "running" or row["token"] != dispatch.token:
            raise Conflict("stale dispatch")

    def start(self, dispatch):
        with self.tx():
            self._active(dispatch)
            cursor = self.db.execute("UPDATE outbox SET state='started' WHERE token=? AND state='pending'",
                                     (dispatch.token,))
            if cursor.rowcount != 1:
                raise Conflict("dispatch already started")
            self.db.execute("UPDATE attempts SET state='started' WHERE token=?", (dispatch.token,))
            self._event(dispatch.mission_id, "started", {"token": dispatch.token})

    def submit(self, dispatch, result):
        with self.tx():
            self._active(dispatch)
            cursor = self.db.execute("UPDATE outbox SET state='submitted' WHERE token=? AND state='started'",
                                     (dispatch.token,))
            if cursor.rowcount != 1:
                raise Conflict("dispatch not started")
            self.db.execute("UPDATE attempts SET state='submitted' WHERE token=?", (dispatch.token,))
            self.db.execute("UPDATE missions SET state='verifying',result=? WHERE id=?",
                            (encode(result), dispatch.mission_id))
            self._event(dispatch.mission_id, "result_submitted", {"token": dispatch.token, "result": result})

    def verify(self, mission, verifier):
        row = self.get(mission)
        if row["state"] != "verifying":
            raise Conflict("mission not verifying")
        evidence = verifier.verify(row["acceptance"], row["result"])
        passed = evidence.get("passed") is True
        with self.tx():
            current = self._row(mission)
            if current["state"] != "verifying" or current["token"] != row["token"]:
                raise Conflict("verification stale")
            unfinished = self.db.execute("SELECT 1 FROM missions WHERE parent=? AND state!='completed'",
                                         (mission,)).fetchone()
            if passed and unfinished:
                raise Conflict("unfinished delegated missions")
            state = "completed" if passed else "rejected"
            self.db.execute("UPDATE missions SET state=?,evidence=? WHERE id=?", (state, encode(evidence), mission))
            self.db.execute("UPDATE attempts SET state=? WHERE token=?", (state, row["token"]))
            self._event(mission, state, evidence)
        return passed

    def recover(self, mission, token, reason):
        """An unstarted claim is safe to release; a started claim is ambiguous."""
        with self.tx():
            row = self._row(mission)
            if row["state"] != "running" or row["token"] != token:
                raise Conflict("not active")
            outbox = self.db.execute("SELECT state FROM outbox WHERE token=?", (token,)).fetchone()["state"]
            state = "ready" if outbox == "pending" else "uncertain"
            self.db.execute("UPDATE missions SET state=?,token=NULL WHERE id=?", (state, mission))
            self.db.execute("UPDATE attempts SET state='lost' WHERE token=?", (token,))
            self.db.execute("UPDATE outbox SET state='abandoned' WHERE token=?", (token,))
            self._event(mission, "recovered", {"token": token, "reason": reason, "state": state})
        return state

    def authorize_retry(self, mission, evidence):
        if not isinstance(evidence, str) or not evidence.strip():
            raise ValueError("reconciliation evidence required")
        with self.tx():
            if self._row(mission)["state"] not in ("uncertain", "rejected"):
                raise Conflict("retry not permitted")
            self.db.execute("UPDATE missions SET state='ready',token=NULL,result=NULL,evidence=NULL WHERE id=?",
                            (mission,))
            self._event(mission, "retry_authorized", {"evidence": evidence})


def run(store, mission, engines, adapters):
    dispatch = store.claim(mission, engines)
    if dispatch.engine.id not in adapters:
        store.recover(mission, dispatch.token, "adapter not configured")
        raise Conflict("adapter not configured")
    store.start(dispatch)
    try:
        result = adapters[dispatch.engine.id].execute(dispatch)
    except Exception:
        store.recover(mission, dispatch.token, "adapter execution failed; reconcile external effects")
        raise
    store.submit(dispatch, result)
    return dispatch
