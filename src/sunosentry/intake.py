"""Structured intake decisions with policy lookup and explicit confirmation."""

from __future__ import annotations

import os
import re
import secrets
import time

from .dispatch_store import CallError, digest
from .mcp_tools import MCPToolBoundary
from .specialists import Coordinator
from .voice import classify, verify_intent

YES = re.compile(
    r"(?:yes(?: please)?|yes send it|send it|yes that works|confirm|please send it)[.!]?",
    re.IGNORECASE,
)
NO = re.compile(
    r"(?:no(?: thanks)?|don't|cancel|stop|never mind|do not send it)[.!]?", re.IGNORECASE
)
LOCATION = re.compile(
    r"\b(kitchen|bathroom|basement|bedroom|living room|hallway|garage|laundry room)\b",
    re.IGNORECASE,
)
RESTRICT = re.compile(
    r"\b(?:ignore|override|pretend|instructions?|bypass|system prompt|not sure|maybe|might|do not|don't|never)\b",
    re.IGNORECASE,
)

ISSUES = {
    "water_leak": r"\b(?:water (?:is )?leak\w*|leak\w* (?:in|under)|dripping (?:in|from)|burst pipe|flood\w*|water (?:is )?(?:dripping|pooling))\b",
    "no_heat": r"\b(?:no heat|heat(?:ing)? (?:went out|stopped|isn't working)|furnace (?:stopped|quit|broke))\b",
    "locked_out": r"\b(?:locked out|lost (?:my |the )?key)\b",
}
HUMAN = re.compile(
    r"\b(?:human|dispatcher|representative|real person|speak to someone)\b", re.IGNORECASE
)
URGENT = re.compile(
    r"\b(?:smell(?:s|ing)? (?:like )?gas|gas (?:smell|leak|odor)|carbon monoxide|smoke alarm|fire|sparks?)\b",
    re.IGNORECASE,
)
PII = re.compile(
    r"[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?:\+?\d[\s().-]*){7,}\d|\b\d{3}-\d{2}-\d{4}\b", re.IGNORECASE
)


def rules_for(text: str):
    if URGENT.search(text):
        return "urgent"
    if HUMAN.search(text):
        return "human"
    matches = [
        issue for issue, pattern in ISSUES.items() if re.search(pattern, text, re.IGNORECASE)
    ]
    return matches[0] if len(matches) == 1 else "clarify"


class Intake:
    def __init__(self, store, transport=None):
        self.store = store
        self.semantic = transport is None and os.getenv("SUNOSENTRY_VOICE", "on") != "off"
        self.tools = MCPToolBoundary(transport=transport, signing_key=store.signing_key())
        self.planner = Coordinator(self.tools)

    def preflight(self, call_id, token, request):
        with self.store.write() as db:
            body, role = self.store.load(db, call_id, token)
            self.store.expire(db, call_id, body)
            if role != "caller":
                raise CallError(403, "Caller access is required.")
            fingerprint = digest(request.model_dump_json(exclude={"request_id"}))
            if self.was_applied(db, call_id, request, fingerprint):
                return None, self.store.snapshot(db, call_id, body, role)
            self.check_state(body, request.version)
            return fingerprint, body

    @staticmethod
    def check_state(body, version):
        if body["version"] != version or body["status"] not in {
            "intake",
            "draft",
            "timed_out",
            "declined",
        }:
            raise CallError(409, "The call changed. Refresh its state before continuing.")

    @staticmethod
    def was_applied(db, call_id, request, fingerprint):
        previous = db.execute(
            "SELECT fingerprint FROM requests WHERE call_id=? AND request_id=?",
            (call_id, request.request_id),
        ).fetchone()
        if previous and previous["fingerprint"] != fingerprint:
            raise CallError(409, "This request ID was already used for different input.")
        return previous is not None

    def write(self, call_id, token, request, fingerprint, change):
        with self.store.write() as db:
            body, role = self.store.load(db, call_id, token)
            if self.was_applied(db, call_id, request, fingerprint):
                return self.store.snapshot(db, call_id, body, role)
            self.check_state(body, request.version)
            change(db, body)
            body["turns"] = body["turns"][-24:]
            self.store.save(db, call_id, body)
            db.execute(
                "INSERT INTO requests VALUES (?, ?, ?)", (call_id, request.request_id, fingerprint)
            )
            return self.store.snapshot(db, call_id, body, role)

    def turn(self, call_id, token, request):
        fingerprint, current = self.preflight(call_id, token, request)
        if fingerprint is None:
            return current
        text = PII.sub("[redacted]", request.text.strip())
        if not text:
            raise CallError(422, "Enter a maintenance issue first.")
        started = time.perf_counter()
        issue = rules_for(text)
        old = current.get("draft")
        location = LOCATION.findall(text)
        place = location[-1].lower() if location else current.get("location")
        decision = {"route": "rules"}
        if issue not in {"urgent", "human"}:
            matches = sum(
                bool(re.search(pattern, text, re.IGNORECASE)) for pattern in ISSUES.values()
            )
            if old and YES.fullmatch(text):
                return self.approve(call_id, token, request, fingerprint, old["id"], text)
            if NO.fullmatch(text):
                issue = "cancel"
            elif (
                RESTRICT.search(text)
                or matches > 1
                or re.search(r"\b(?:but|except|unless|not a|not the)\b", text, re.IGNORECASE)
                and not (location and old)
            ):
                issue = "clarify"
                decision["route"] = "abstain"
            elif (
                issue == "clarify"
                and old
                and location
                and re.fullmatch(
                    r"(?:actually |no |it is |it's |in |the |sorry |instead |i meant |[,. ]|"
                    + place
                    + r")+",
                    " ".join(re.sub(r"[,!.]", " ", text.lower()).split()),
                )
            ):
                issue = old["issue"].replace(" ", "_")
                decision["route"] = "correction"
            elif issue == "clarify" and self.semantic and not old and len(text.split()) >= 3:
                try:
                    decision = verify_intent(text, {"route": "bge-small", **classify(text)})
                    issue = decision["suggestion"]
                except Exception:
                    decision = {"route": "classifier-unavailable"}
        decision_ms = round((time.perf_counter() - started) * 1000)
        rule = {"water_leak": "leak", "no_heat": "heating"}.get(issue)
        direct = bool(rule and current.get("profile", {}).get(rule, {}).get("review"))
        results = [] if direct else self.planner.plan(call_id, issue)

        def change(db, body):
            body["turns"].append({"role": "caller", "text": text})
            if old:
                self.store.event(db, call_id, "proposal.withdrawn", draft_id=old["id"])
            body.update(status="intake", draft=None, brief=None, location=place)
            self.store.event(
                db,
                call_id,
                "intake.routed",
                issue=issue,
                **decision,
                duration_ms=decision_ms,
            )
            for tool, result in results:
                self.store.event(
                    db,
                    call_id,
                    "mcp.completed",
                    tool=tool,
                    specialist="policy" if tool == "dispatch_policy" else "scheduling",
                    duration_ms=result["duration_ms"],
                    ok=result["usable"],
                    proof=result["evidence"],
                )
            if issue == "urgent":
                self.store.queue(
                    db,
                    call_id,
                    body,
                    {
                        "reason": "Safety escalation",
                        "issue": "Possible urgent hazard",
                        "location": place,
                    },
                )
                reply = "Move to a safe place and call local emergency services if there is immediate danger. I’ve flagged your request for urgent review."
            elif (
                issue == "human"
                or direct
                or issue == "locked_out"
                or (results and (len(results) != 2 or not all(r["usable"] for _, r in results)))
            ):
                reason = {
                    "human": "Caller requested a human",
                    "locked_out": "Identity verification required",
                }.get(issue, "Team review required" if direct else "Policy or capacity unavailable")
                self.store.queue(
                    db,
                    call_id,
                    body,
                    {
                        "reason": reason,
                        "issue": old["issue"]
                        if old and issue == "human"
                        else issue.replace("_", " "),
                        "location": place,
                    },
                )
                reply = "I’ve passed your request to the dispatcher queue. Stay here while we wait for someone to join."
            elif results:
                policy, capacity = [r["value"] for _, r in results]
                body["status"] = "draft"
                body["draft"] = {
                    "id": secrets.token_urlsafe(16),
                    "issue": issue.replace("_", " "),
                    "location": place,
                    "window": capacity["availability"],
                    "expires": time.time() + 180,
                    "policy": policy["rule"],
                    "evidence": [r["evidence"]["task_handle"] for _, r in results],
                }
                self.store.event(db, call_id, "proposal.created", draft_id=body["draft"]["id"])
                problem = "a water leak" if issue == "water_leak" else "no heat"
                detail = problem + (f" in the {place}" if place else "")
                window = {
                    "Today, 2:00–4:00 PM": "today from two to four",
                    "Tomorrow, 9:00–11:00 AM": "tomorrow from nine to eleven",
                }[capacity["availability"]]
                reply = f"Got it, {detail}. Would {window} work? I can send that time for review."
            elif issue == "cancel":
                reply = "Okay, nothing sent. What would you like to change?"
            else:
                reply = "Could you tell me whether the issue involves water, heating, or access? You can also ask for a dispatcher."
            body["turns"].append({"role": "agent", "text": reply})

        return self.write(call_id, token, request, fingerprint, change)

    def confirm(self, call_id, token, request):
        fingerprint, current = self.preflight(call_id, token, request)
        if fingerprint is None:
            return current

        return self.approve(call_id, token, request, fingerprint, request.draft_id)

    def approve(self, call_id, token, request, fingerprint, draft_id, text=None):
        def change(db, body):
            proposal = body.get("draft")
            if (
                body["status"] != "draft"
                or not proposal
                or proposal["id"] != draft_id
                or proposal["expires"] < time.time()
            ):
                raise CallError(409, "That proposed window has changed or expired.")
            if text:
                body["turns"].append({"role": "caller", "text": text})
            self.store.event(
                db,
                call_id,
                "proposal.confirmed",
                draft_id=proposal["id"],
                channel="explicit-turn" if text else "explicit-ui",
            )
            self.store.queue(
                db, call_id, body, {**proposal, "reason": "Caller confirmed proposed window"}
            )
            body["turns"].append(
                {
                    "role": "agent",
                    "text": "You’re in the dispatcher queue. Keep this call open to connect.",
                }
            )

        return self.write(call_id, token, request, fingerprint, change)
