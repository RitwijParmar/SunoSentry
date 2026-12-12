"""Transactional call state, dispatcher queue, and append-only audit events."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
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


class Postgres:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, query, args=()):
        return self.conn.execute(query.replace("?", "%s"), args)


class CallStore:
    def __init__(self, path: Path, wait_seconds: int = 90):
        self.url = os.getenv("SUNOSENTRY_DATABASE_URL")
        self.operators = json.loads(os.getenv("SUNOSENTRY_OPERATORS", "{}"))
        if (
            not isinstance(self.operators, dict)
            or any(
                not k or not isinstance(v, str) or len(v) < 32 for k, v in self.operators.items()
            )
            or len(set(self.operators.values())) != len(self.operators)
        ):
            raise ValueError("Operators need unique tokens of at least 32 characters")
        self.staff = {digest(v): k for k, v in self.operators.items()}
        if not self.url:
            path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.wait_seconds = wait_seconds
        schema = """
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
            """
        if self.url:
            schema = schema.replace(
                "INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY"
            ).replace(" REAL ", " DOUBLE PRECISION ")
            with self.write() as db:
                db.execute("SELECT pg_advisory_xact_lock(712255)")
                for statement in schema.split(";"):
                    if statement.strip():
                        db.execute(statement)
        else:
            with sqlite3.connect(self.path, timeout=5) as db:
                db.execute("PRAGMA journal_mode=WAL")
                db.executescript(schema)

        from .workspaces import Workspaces

        self.workspaces = Workspaces(self)

    @contextmanager
    def write(self):
        if self.url:
            import psycopg
            from psycopg.rows import dict_row

            with psycopg.connect(self.url, row_factory=dict_row, connect_timeout=5) as conn:
                yield Postgres(conn)
            return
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
            db.execute(
                "INSERT INTO settings VALUES ('signing_key', ?) ON CONFLICT(name) DO NOTHING",
                (secrets.token_hex(32),),
            )
            return db.execute("SELECT value FROM settings WHERE name='signing_key'").fetchone()[
                "value"
            ]

    def create(self, workspace=""):
        call_id, caller, dispatcher = (secrets.token_urlsafe(24) for _ in range(3))
        now = time.time()
        with self.write() as db:
            from .workspaces import Profile

            settings = self.workspaces.read(db, workspace)
            scope = self.workspaces.scope(workspace)
            profile = Profile(**settings["profile"])
            body = {
                "version": 0,
                "status": "intake",
                "draft": None,
                "brief": None,
                "profile": settings["profile"],
                "revision": settings["version"],
                "turns": [{"role": "agent", "text": profile.welcome()}],
            }
            if scope:
                db.execute("INSERT INTO workspace_calls VALUES (?,?)", (call_id, scope))
            db.execute(
                "INSERT INTO calls VALUES (?, ?, ?, ?, ?)",
                (call_id, digest(caller), digest(dispatcher), now + 3600, json.dumps(body)),
            )
            self.event(
                db, call_id, "call.started", revision=settings["version"], voice=profile.voice
            )
            return {
                "id": call_id,
                "caller": caller,
                "dispatcher": None if self.staff else dispatcher,
                **body,
            }

    def maintain(self):
        now = time.time()
        with self.write() as db:
            if self.url:
                db.execute("SELECT id FROM calls WHERE expires<? FOR UPDATE", (now,))
            db.execute(
                "DELETE FROM workspaces WHERE id<>'shared' AND updated<?", (int(now) - 2592000,)
            )
            for table in ("requests", "audit", "queue", "workspace_calls"):
                db.execute(
                    f"DELETE FROM {table} WHERE call_id IN (SELECT id FROM calls WHERE expires < ?)",
                    (now,),
                )
            db.execute("DELETE FROM calls WHERE expires < ?", (now,))
            expired = db.execute(
                "SELECT calls.id, calls.body FROM queue JOIN calls ON calls.id=queue.call_id "
                "WHERE queue.status IN ('queued','accepted','connected') AND queue.deadline<?"
                + (" FOR UPDATE OF calls" if self.url else ""),
                (now,),
            ).fetchall()
            for row in expired:
                self.expire(db, row["id"], json.loads(row["body"]))

    @staticmethod
    def event(db, call_id, name, **data):
        db.execute(
            "INSERT INTO audit(call_id, at, event, data) VALUES (?, ?, ?, ?)",
            (call_id, time.time(), name, json.dumps(data)),
        )

    def load(self, db, call_id, token):
        row = db.execute(
            "SELECT * FROM calls WHERE id=? AND expires>?" + (" FOR UPDATE" if self.url else ""),
            (call_id, time.time()),
        ).fetchone()
        if not row:
            raise CallError(404, "Call expired or unavailable.")
        token_hash = digest(token)
        role = next(
            (
                role
                for role in ("caller", "dispatcher")
                if hmac.compare_digest(row[role], token_hash)
            ),
            None,
        )
        if self.staff:
            if role == "dispatcher":
                role = None
            if token_hash in self.staff:
                role = "dispatcher"
        if (
            not role
            and not self.staff
            and len(token) == 64
            and db.execute(
                "SELECT 1 FROM workspace_calls WHERE call_id=? AND workspace=?",
                (call_id, token_hash),
            ).fetchone()
        ):
            role = "dispatcher"
        if role is None:
            raise CallError(403, "This link does not grant access to the call.")
        body = json.loads(row["body"])
        if (
            role == "dispatcher"
            and self.staff
            and (not body["brief"] or body.get("owner") not in {None, self.staff[token_hash]})
        ):
            raise CallError(403, "This request isn't assigned to you.")
        return body, role

    def snapshot(self, db, call_id, body, role):
        events = db.execute(
            "SELECT seq, at, event, data FROM audit WHERE call_id=? ORDER BY seq DESC LIMIT 80",
            (call_id,),
        ).fetchall()
        return {
            "id": call_id,
            "role": role,
            **body,
            "draft": body["draft"] if role == "caller" else None,
            "brief": body["brief"],
            "turns": body["turns"] if role == "caller" else [],
            "events": [
                dict(seq=e["seq"], at=e["at"], event=e["event"], **json.loads(e["data"]))
                for e in reversed(events)
            ]
            if role == "caller" or self.staff
            else [],
        }

    @staticmethod
    def save(db, call_id, body):
        body["version"] += 1
        db.execute("UPDATE calls SET body=? WHERE id=?", (json.dumps(body), call_id))

    def expire(self, db, call_id, body):
        row = db.execute(
            "SELECT status, deadline FROM queue WHERE call_id=?", (call_id,)
        ).fetchone()
        if (
            row
            and row["status"] in {"queued", "accepted", "connected"}
            and row["deadline"] < time.time()
        ):
            body.update(
                status="timed_out",
                owner=None,
                audio_verified=False,
                receivers={},
                active={},
                deadline=None,
            )
            db.execute("UPDATE queue SET status='timed_out' WHERE call_id=?", (call_id,))
            self.event(db, call_id, "handoff.timed_out")
            self.save(db, call_id, body)

    def state(self, call_id, token):
        with self.write() as db:
            body, role = self.load(db, call_id, token)
            self.expire(db, call_id, body)
            return self.snapshot(db, call_id, body, role)

    def wait_for(self, body):
        return (
            self.wait_seconds
            if self.wait_seconds != 90
            else body.get("profile", {}).get("wait", 90)
        )

    def queue(self, db, call_id, body, brief):
        from .workspaces import Profile, assignment

        team, priority = assignment(
            body.get("profile") or Profile().model_dump(), brief["issue"], brief["reason"]
        )
        brief = {**brief, "team": team, "priority": priority}
        db.execute(
            "INSERT INTO queue VALUES (?, 'queued', ?) ON CONFLICT(call_id) DO UPDATE "
            "SET status='queued', deadline=excluded.deadline",
            (call_id, time.time() + self.wait_for(body)),
        )
        body.update(
            status="queued",
            brief=brief,
            draft=None,
            owner=None,
            attempt=secrets.token_hex(12),
            audio_verified=False,
            receivers={},
            active={},
            queued_at=time.time(),
            deadline=time.time() + self.wait_for(body),
        )
        self.event(
            db, call_id, "handoff.queued", reason=brief["reason"], team=team, priority=priority
        )

    def operator(self, call_id, token, action):
        with self.write() as db:
            body, role = self.load(db, call_id, token)
            self.expire(db, call_id, body)
            if role != "dispatcher":
                raise CallError(403, "Dispatcher access is required.")
            owner = self.staff.get(digest(token), "Dispatcher")
            target = {
                "accept": "accepted",
                "decline": "declined",
                "resolve": "resolved",
                "acknowledge": "acknowledged",
            }[action]
            expected = {
                "accept": {"queued"},
                "decline": {"queued"},
                "resolve": {"connected", "acknowledged"},
                "acknowledge": {"callback_requested"},
            }
            if body["status"] == target:
                return self.snapshot(db, call_id, body, role)
            if body["status"] not in expected[action]:
                raise CallError(409, "The queue has changed. Refresh this request.")
            if (
                action == "resolve"
                and body["status"] == "connected"
                and not body.get("audio_verified")
            ):
                raise CallError(409, "Wait for audio in both directions before resolving.")
            body.update(
                status=target,
                owner=None if action == "decline" else owner,
                deadline=time.time() + self.wait_for(body) if action == "accept" else None,
            )
            self.persist_queue(db, call_id, body)
            self.event(db, call_id, f"handoff.{target}")
            return self.snapshot(db, call_id, body, role)

    def persist_queue(self, db, call_id, body):
        db.execute(
            "UPDATE queue SET status=?, deadline=? WHERE call_id=?",
            (body["status"], body.get("deadline") or 0, call_id),
        )
        self.save(db, call_id, body)

    def inbox(self, token):
        name = self.staff.get(digest(token))
        if self.staff and not name:
            raise CallError(403, "Enter a valid staff access key.")
        scope = "shared" if self.staff else self.workspaces.scope(token, True)
        with self.write() as db:
            rows = db.execute(
                "SELECT calls.id,body FROM calls JOIN queue ON calls.id=queue.call_id "
                "JOIN workspace_calls w ON calls.id=w.call_id WHERE expires>? AND w.workspace=? "
                "AND queue.status IN ('queued','accepted','connected','callback_requested','acknowledged') "
                "ORDER BY deadline LIMIT 200",
                (time.time(), scope),
            ).fetchall()
            items = []
            for row in rows:
                body = json.loads(row["body"])
                if self.staff and body.get("owner") not in {None, name}:
                    continue
                items.append(
                    {
                        "id": row["id"],
                        "status": body["status"],
                        "brief": body["brief"],
                        "queued_at": body.get("queued_at"),
                        "deadline": body.get("deadline"),
                        "owner": body.get("owner"),
                    }
                )
            items.sort(
                key=lambda x: (
                    {"Urgent": 0, "High": 1}.get(x["brief"].get("priority"), 2),
                    x["queued_at"] or 0,
                )
            )
            return {"operator": name or "Workspace operator", "items": items}

    def caller_action(self, call_id, token, action, version):
        with self.write() as db:
            body, role = self.load(db, call_id, token)
            self.expire(db, call_id, body)
            if role != "caller":
                raise CallError(403, "Caller only.")
            if body["version"] != version or body["status"] in {"ended", "resolved"}:
                raise CallError(409, "The call has changed.")
            if action == "callback":
                if not body.get("profile", {}).get("follow_up", True):
                    raise CallError(409, "Follow-up requests are disabled for this workspace.")
                if body["status"] not in {"timed_out", "declined", "accepted", "queued"}:
                    raise CallError(409, "No transfer to follow up.")
                body.update(status="callback_requested", owner=None, deadline=None)
            elif action == "retry":
                if body["status"] not in {"timed_out", "declined"}:
                    raise CallError(409, "No failed transfer.")
                self.queue(db, call_id, body, body["brief"])
                self.save(db, call_id, body)
                return self.snapshot(db, call_id, body, role)
            else:
                body.update(status="ended", deadline=None, draft=None)
            self.event(db, call_id, "call." + body["status"])
            self.persist_queue(db, call_id, body)
            return self.snapshot(db, call_id, body, role)

    def connection(self, call_id, token, connected, attempt=None, proof=None):
        with self.write() as db:
            body, role = self.load(db, call_id, token)
            self.expire(db, call_id, body)
            if attempt and body.get("attempt") != attempt:
                raise CallError(409, "Expired media session.")
            if body["status"] not in {"accepted", "connected"}:
                if not connected:
                    return self.snapshot(db, call_id, body, role)
                raise CallError(409, "No active transfer.")
            now = time.time()
            if not connected:
                body.update(
                    status="accepted",
                    receivers={},
                    active={},
                    audio_verified=False,
                    deadline=now + self.wait_for(body),
                )
                self.event(db, call_id, "media.disconnected", role=role)
            else:
                if proof:
                    body["active"][role] = now
                    if (
                        proof.samples >= 800
                        and proof.rms >= 0.001
                        and role not in body["receivers"]
                    ):
                        body["receivers"][role] = True
                        self.event(
                            db,
                            call_id,
                            "media.energy",
                            role=role,
                            rms=round(proof.rms, 5),
                            samples=proof.samples,
                        )
                else:
                    body["active"] = {"caller": now, "dispatcher": now}
                if len(body["active"]) == 2:
                    if body["status"] != "connected":
                        self.event(db, call_id, "handoff.connected")
                    body.update(
                        status="connected",
                        deadline=min(body["active"].values()) + self.wait_for(body),
                    )
                if len(body["receivers"]) == 2 and not body["audio_verified"]:
                    body["audio_verified"] = True
                    self.event(db, call_id, "media.bidirectional", source="browser-reported")
            self.persist_queue(db, call_id, body)
            return self.snapshot(db, call_id, body, role)
