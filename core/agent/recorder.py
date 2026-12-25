# core/agent/recorder.py
"""What the owner's console shows of a run beyond its events: every model call with its exact messages, tokens and time, and
every document lookup. Kept DAYS days, whatever the run's own keeping time is. The runner opens one recorder per run; it also
carries the owner's live prompts and, for a run the owner started again, the changed models and prompts.

A run must never fail because of its recording: every database error in here is swallowed."""
import json
import logging
import sqlite3
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar

DAYS = 7
SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_details(id INTEGER PRIMARY KEY AUTOINCREMENT, prefix TEXT NOT NULL, run_id TEXT NOT NULL,
  step TEXT NOT NULL, kind TEXT NOT NULL, at REAL NOT NULL, ms INTEGER NOT NULL, payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS agent_details_run ON agent_details(prefix, run_id, id);
CREATE INDEX IF NOT EXISTS agent_details_at ON agent_details(at);
"""
_run: ContextVar = ContextVar("recorded_run", default=None)
_step: ContextVar = ContextVar("recorded_step", default="")
log = logging.getLogger(__name__)


def ensure(conn) -> None:
    for statement in SCHEMA.split(";"):                  # not executescript: that would commit an open transaction
        if statement.strip():
            conn.execute(statement)


def expire(conn, now: float) -> None:
    ensure(conn)
    conn.execute("DELETE FROM agent_details WHERE at<?", (now - DAYS * 86400,))


def add(conn, prefix: str, run_id: str, step: str, kind: str, at: float, ms: float, payload: dict) -> None:
    conn.execute("INSERT INTO agent_details(prefix, run_id, step, kind, at, ms, payload) VALUES (?,?,?,?,?,?,?)",
                 (prefix, run_id, step, kind, at, int(ms), json.dumps(payload, default=str, ensure_ascii=False)))


class Recorder:
    def __init__(self, conn, prefix: str, run_id: str):
        self.conn, self.prefix, self.run_id = conn, prefix, run_id
        self.prompts: dict = {}                          # prompt id -> {"version", "text"}: the owner's text instead of the code's
        self.models: dict = {}                           # setting -> model, for a run the owner started again
        self._lock = threading.Lock()                    # steps and scenarios run side by side

    def add(self, kind: str, at: float, ms: float, payload: dict) -> None:
        try:
            with self._lock:
                add(self.conn, self.prefix, self.run_id, _step.get(), kind, at, ms, payload)
        except (sqlite3.Error, TypeError, ValueError) as exc:
            log.warning("run details not recorded: %s", type(exc).__name__)


def current() -> Recorder | None:
    return _run.get()


@contextmanager
def run(db_path: str, prefix: str, run_id: str):
    """Record everything that happens inside, also in threads that copy this context (LangGraph's and ours do)."""
    from core.control import prompts
    from core.db import connect
    conn, rec = None, None
    try:
        conn = connect(db_path)
        expire(conn, time.time())
        rec = Recorder(conn, prefix, run_id)
        rec.models, rec.prompts = prompts.for_run(conn, prefix, run_id)
    except (sqlite3.Error, ValueError, KeyError) as exc:
        log.warning("run details are off for this run: %s", type(exc).__name__)
    token = _run.set(rec)
    try:
        yield rec
    finally:
        _run.reset(token)
        if conn is not None:
            conn.close()


@contextmanager
def step(name: str):
    token = _step.set(name)
    try:
        yield
    finally:
        _step.reset(token)


def lookup(source: str, ask: str, kept: int, total: int, docs: list[dict], note: str, stats: list | None = None, ms: float = 0) -> None:
    """One search of the agent. Each document: title, tag, text, distance (None when the match is exact), kept, url."""
    rec = current()
    if rec is not None:
        rec.add("lookup", time.time(), ms, {"source": source, "ask": ask, "kept": kept, "total": total, "docs": docs, "note": note,
                                            "stats": stats or []})
