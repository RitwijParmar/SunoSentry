"""Validated, versioned workspace profiles. Never accept tool names or policy text."""

import hashlib
import hmac
import json
import os
import re
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .dispatch_store import CallError

Team = Literal["Maintenance", "Facilities", "Resident services", "Front desk"]
Voice = Literal["af_heart", "af_bella", "am_michael", "am_fenrir"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Route(Strict):
    team: Team
    priority: Literal["Standard", "High"] = "Standard"
    review: bool = Field(default=False, strict=True)


class Profile(Strict):
    name: str = Field(
        default="Property services", min_length=2, max_length=42, pattern=r"^[\w .&'’-]+$"
    )
    agent: str = Field(
        default="Mira", min_length=2, max_length=18, pattern=r"^[A-Za-z][A-Za-z '-]+$"
    )
    voice: Voice = "af_heart"
    greeting: Literal["repair", "concise", "welcoming"] = "repair"
    accent: Literal["teal", "indigo", "berry"] = "teal"
    wait: int = Field(default=90, ge=30, le=600, strict=True)
    follow_up: bool = Field(default=True, strict=True)
    leak: Route = Route(team="Maintenance", priority="High")
    heating: Route = Route(team="Facilities", priority="High")
    access: Team = "Front desk"
    general: Team = "Resident services"

    def welcome(self):
        return {
            "repair": f"Hi, I'm {self.agent}. What needs fixing today?",
            "concise": f"Hello, this is {self.agent}. How can I help?",
            "welcoming": f"Welcome! I'm {self.agent}. Tell me what's going on, and we'll take it from there.",
        }[self.greeting]


class Publication(Strict):
    version: int = Field(ge=0, strict=True)
    profile: Profile


def assignment(profile, issue, reason):
    # Safety escalations and access verification cannot be disabled by a workspace.
    if reason == "Safety escalation":
        return "Safety", "Urgent"
    if reason == "Caller requested a human":
        return profile["general"], "Standard"
    if issue == "locked out":
        return profile["access"], "High"
    kind = {"water leak": "leak", "no heat": "heating"}.get(issue)
    if kind:
        r = profile[kind]
        return r["team"], r["priority"]
    return profile["general"], "Standard"


class Preview(Strict):
    profile: Profile
    issue: Literal["leak", "heating", "access", "general", "safety"]

    def result(self):
        issue, reason = {
            "leak": ("water leak", ""),
            "heating": ("no heat", ""),
            "access": ("locked out", "Identity verification required"),
            "general": ("human", "Caller requested a human"),
            "safety": ("Possible urgent hazard", "Safety escalation"),
        }[self.issue]
        team, priority = assignment(self.profile.model_dump(), issue, reason)
        rule = getattr(self.profile, self.issue, None)
        plan = (
            "Team review"
            if not isinstance(rule, Route) or rule.review
            else "Check availability, then ask for confirmation"
        )
        return {"team": team, "priority": priority, "handling": reason or plan}


class Workspaces:
    def __init__(self, store):
        self.store = store
        self.shared = bool(store.staff)
        self.admin = os.getenv("SUNOSENTRY_ADMIN_KEY", "")
        if self.admin and (len(self.admin) < 32 or self.admin in store.operators.values()):
            raise ValueError("Use a separate admin credential, at least 32 characters")
        with self.store.write() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS workspaces (id TEXT PRIMARY KEY, version INTEGER NOT NULL, history TEXT NOT NULL, updated BIGINT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS workspace_calls (call_id TEXT PRIMARY KEY, workspace TEXT NOT NULL)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS calls_by_workspace ON workspace_calls(workspace)"
            )

    def scope(self, key, edit=False):
        if self.shared:
            if edit and not (self.admin and hmac.compare_digest(key.encode(), self.admin.encode())):
                raise CallError(403, "Administrator access required.")
            return "shared"
        if not key and not edit:
            return None
        if not re.fullmatch(r"[a-fA-F0-9]{64}", key):
            raise CallError(403, "Invalid workspace key.")
        return hashlib.sha256(key.encode()).hexdigest()

    def read(self, db, key, edit=False):
        scope = self.scope(key, edit)
        row = (
            db.execute("SELECT history FROM workspaces WHERE id=?", (scope,)).fetchone()
            if scope
            else None
        )
        history = (
            json.loads(row["history"])
            if row
            else [{"version": 0, "profile": Profile().model_dump(), "at": None}]
        )
        admin = (
            self.shared and self.admin and hmac.compare_digest(key.encode(), self.admin.encode())
        )
        can_edit = bool(admin if self.shared else scope)
        return {
            "mode": "shared" if self.shared else "personal",
            "editable": can_edit,
            "history": history if can_edit else [],
            **history[-1],
        }

    def publish(self, key, request):
        scope = self.scope(key, True)
        with self.store.write() as db:
            current = self.read(db, key, True)
            if request.version != current["version"]:
                raise CallError(409, "Another tab published a change. Reload before editing.")
            item = {
                "version": request.version + 1,
                "at": int(time.time()),
                "profile": request.profile.model_dump(),
            }
            history = (current["history"] + [item])[-8:]
            changed = db.execute(
                "INSERT INTO workspaces VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE "
                "SET version=excluded.version,history=excluded.history,updated=excluded.updated "
                "WHERE workspaces.version=?",
                (scope, item["version"], json.dumps(history), item["at"], request.version),
            )
            if not changed.rowcount:
                raise CallError(409, "Settings changed. Reload before publishing.")
            return self.read(db, key, True)
