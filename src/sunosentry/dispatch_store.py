"""Transactional call state, dispatcher queue, and append-only audit events."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path


class CallError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class CallStore:
    def __init__(self, path: Path, wait_seconds: int = 90):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.wait_seconds = wait_seconds
        with sqlite3.connect(self.path, timeout=5) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS calls (
                    id TEXT PRIMARY KEY, caller TEXT NOT NULL, dispatcher TEXT NOT NULL,
                    expires REAL NOT NULL, body TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, call_id TEXT NOT NULL,
                    at REAL NOT NULL, event TEXT NOT NULL, data TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS audit_by_call ON audit(call_id, seq);
                CREATE TABLE IF NOT EXISTS requests (
                    call_id TEXT NOT NULL, request_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
                    PRIMARY KEY (call_id, request_id)
                );
                CREATE TABLE IF NOT EXISTS queue (
                    call_id TEXT PRIMARY KEY, status TEXT NOT NULL, deadline REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
            """)

    @contextmanager
    def write(self):
        connection = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def signing_key(self):
        with self.write() as db:
            db.execute("INSERT OR IGNORE INTO settings VALUES ('signing_key', ?)", (secrets.token_hex(32),))
            return db.execute("SELECT value FROM settings WHERE name='signing_key'").fetchone()[0]

    def create(self):
        call_id, caller, dispatcher = (secrets.token_urlsafe(24) for _ in range(3))
        now = time.time()
        with self.write() as db:
            body = {"version": 0, "status": "intake", "draft": None, "brief": None,
                    "turns": [{"role": "agent", "text": "What maintenance issue can I help you with today?"}]}
            db.execute("INSERT INTO calls VALUES (?, ?, ?, ?, ?)",
                       (call_id, digest(caller), digest(dispatcher), now + 3600, json.dumps(body)))
            self.event(db, call_id, "call.started")
            return {"id": call_id, "caller": caller, "dispatcher": dispatcher, **body}

    def maintain(self):
        now = time.time()
        with self.write() as db:
            for table in ("requests", "audit", "queue"):
                db.execute(f"DELETE FROM {table} WHERE call_id IN (SELECT id FROM calls WHERE expires < ?)", (now,))
            db.execute("DELETE FROM calls WHERE expires < ?", (now,))
            expired = db.execute("SELECT calls.id, calls.body FROM queue JOIN calls ON calls.id=queue.call_id "
                                 "WHERE queue.status IN ('queued','accepted') AND queue.deadline<?", (now,)).fetchall()
            for row in expired:
                self.expire(db, row["id"], json.loads(row["body"]))

    @staticmethod
    def event(db, call_id, name, **data):
        db.execute("INSERT INTO audit(call_id, at, event, data) VALUES (?, ?, ?, ?)",
                   (call_id, time.time(), name, json.dumps(data)))

    def load(self, db, call_id, token):
        row = db.execute("SELECT * FROM calls WHERE id=? AND expires>?", (call_id, time.time())).fetchone()
        if not row:
            raise CallError(404, "Call expired or unavailable.")
        token_hash = digest(token)
        role = next((role for role in ("caller", "dispatcher") if hmac.compare_digest(row[role], token_hash)), None)
        if role is None:
            raise CallError(403, "This link does not grant access to the call.")
        return json.loads(row["body"]), role

    def snapshot(self, db, call_id, body, role):
        events = db.execute("SELECT seq, at, event, data FROM audit WHERE call_id=? ORDER BY seq DESC LIMIT 80",
                            (call_id,)).fetchall()
        return {"id": call_id, "role": role, **body,
                "draft": body["draft"] if role == "caller" else None,
                "brief": body["brief"],
                "turns": body["turns"] if role == "caller" else [],
                "events": [dict(seq=e["seq"], at=e["at"], event=e["event"], **json.loads(e["data"]))
                           for e in reversed(events)] if role == "caller" else []}

    @staticmethod
    def save(db, call_id, body):
        body["version"] += 1
        db.execute("UPDATE calls SET body=? WHERE id=?", (json.dumps(body), call_id))

    def expire(self, db, call_id, body):
        row = db.execute("SELECT status, deadline FROM queue WHERE call_id=?", (call_id,)).fetchone()
        if row and row["status"] in {"queued", "accepted"} and row["deadline"] < time.time():
            body["status"] = "timed_out"
            db.execute("UPDATE queue SET status='timed_out' WHERE call_id=?", (call_id,))
            self.event(db, call_id, "handoff.timed_out")
            self.save(db, call_id, body)

    def state(self, call_id, token):
        with self.write() as db:
            body, role = self.load(db, call_id, token)
            self.expire(db, call_id, body)
            return self.snapshot(db, call_id, body, role)

    def queue(self, db, call_id, body, brief):
        db.execute("INSERT INTO queue VALUES (?, 'queued', ?) ON CONFLICT(call_id) DO UPDATE "
                   "SET status='queued', deadline=excluded.deadline", (call_id, time.time() + self.wait_seconds))
        body.update(status="queued", brief=brief, draft=None)
        self.event(db, call_id, "handoff.queued", reason=brief["reason"])

    def operator(self, call_id, token, action):
        with self.write() as db:
            body, role = self.load(db, call_id, token)
            self.expire(db, call_id, body)
            if role != "dispatcher":
                raise CallError(403, "Dispatcher access is required.")
            target = {"accept": "accepted", "decline": "declined"}[action]
            if body["status"] == target:
                return self.snapshot(db, call_id, body, role)
            if body["status"] != "queued":
                raise CallError(409, "There is no waiting transfer to claim.")
            db.execute("UPDATE queue SET status=?, deadline=? WHERE call_id=?",
                       (target, time.time() + self.wait_seconds, call_id))
            body["status"] = target
            self.event(db, call_id, f"handoff.{target}")
            self.save(db, call_id, body)
            return self.snapshot(db, call_id, body, role)

    def connection(self, call_id, token, connected):
        with self.write() as db:
            body, role = self.load(db, call_id, token)
            self.expire(db, call_id, body)
            if connected and body["status"] == "accepted":
                body["status"] = "connected"
                db.execute("UPDATE queue SET status='connected' WHERE call_id=?", (call_id,))
                self.event(db, call_id, "handoff.connected")
                self.save(db, call_id, body)
            if not connected and body["status"] == "connected":
                body["status"] = "accepted"
                db.execute("UPDATE queue SET status='accepted', deadline=? WHERE call_id=?",
                           (time.time() + self.wait_seconds, call_id))
                self.event(db, call_id, "media.disconnected", role=role)
                self.save(db, call_id, body)
            return self.snapshot(db, call_id, body, role)
