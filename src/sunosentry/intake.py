"""Structured intake decisions with policy lookup and explicit confirmation."""
from __future__ import annotations

import re
import secrets
import time

from .dispatch_store import CallError, digest
from .mcp_tools import MCPToolBoundary

ISSUES = {
    "water_leak": r"\b(?:water leak\w*|leak\w* under|burst pipe|flood\w*|water (?:is )?(?:dripping|pooling))\b",
    "no_heat": r"\b(?:no heat|heat(?:ing)? (?:went out|stopped|isn't working)|furnace (?:stopped|quit|broke))\b",
    "locked_out": r"\b(?:locked out|lost (?:my |the )?key)\b",
}
HUMAN = re.compile(r"\b(?:human|dispatcher|representative|real person|speak to someone)\b", re.IGNORECASE)
URGENT = re.compile(r"\b(?:smell(?:s|ing)? (?:like )?gas|gas (?:smell|leak|odor)|carbon monoxide|smoke alarm|fire|sparks?)\b", re.IGNORECASE)
PII = re.compile(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?:\+?\d[\s().-]*){7,}\d|\b\d{3}-\d{2}-\d{4}\b", re.IGNORECASE)
MODEL_IDS = {"onnx-community/whisper-base", "onnx-community/Qwen3-0.6B-ONNX",
             "onnx-community/Qwen3-1.7B-ONNX", "onnx-community/Kokoro-82M-v1.0-ONNX"}


def rules_for(text: str):
    if URGENT.search(text):
        return "urgent"
    if HUMAN.search(text):
        return "human"
    matches = [issue for issue, pattern in ISSUES.items() if re.search(pattern, text, re.IGNORECASE)]
    return matches[0] if len(matches) == 1 else "clarify"


class Intake:
    def __init__(self, store, transport=None):
        self.store = store
        self.tools = MCPToolBoundary(transport=transport, signing_key=store.signing_key())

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
        if body["version"] != version or body["status"] not in {"intake", "draft", "timed_out", "declined"}:
            raise CallError(409, "The call changed. Refresh its state before continuing.")

    @staticmethod
    def was_applied(db, call_id, request, fingerprint):
        previous = db.execute("SELECT fingerprint FROM requests WHERE call_id=? AND request_id=?",
                              (call_id, request.request_id)).fetchone()
        if previous and previous[0] != fingerprint:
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
            db.execute("INSERT INTO requests VALUES (?, ?, ?)", (call_id, request.request_id, fingerprint))
            return self.store.snapshot(db, call_id, body, role)

    def turn(self, call_id, token, request):
        fingerprint, current = self.preflight(call_id, token, request)
        if fingerprint is None:
            return current
        text = PII.sub("[redacted]", request.text.strip())
        if not text:
            raise CallError(422, "Enter a maintenance issue first.")
        issue = rules_for(text)
        if request.issue_hint in ISSUES and issue == "clarify":
            issue = request.issue_hint
        old = current.get("draft")
        results = []
        if issue in {"water_leak", "no_heat"}:
            for tool, args, field in (("dispatch_policy", {"issue_type": issue}, "rule"),
                                      ("capacity_evidence", {"urgency": "priority"}, "availability")):
                result = self.tools.call(tool, args, trace_id=call_id)
                result["usable"] = (result["ok"] and self.tools.verify_evidence(result["evidence"])
                                    and isinstance(result["value"].get(field), str))
                results.append((tool, result))
                if not result["usable"]:
                    break

        def change(db, body):
            body["turns"].append({"role": "caller", "text": text})
            body.update(status="intake", draft=None, brief=None)
            self.store.event(db, call_id, "intake.routed", issue=issue,
                             attempts=[a.model_dump() for a in request.attempts],
                             source="browser-reported" if request.attempts else "server")
            for tool, result in results:
                self.store.event(db, call_id, "mcp.completed", tool=tool, ok=result["usable"], proof=result["evidence"])
            if issue == "urgent":
                self.store.queue(db, call_id, body, {"reason": "Safety escalation", "issue": "Possible urgent hazard"})
                reply = "Move to a safe place and call local emergency services if there is immediate danger. A demo dispatcher can join this call."
            elif issue == "human" or issue == "locked_out" or (results and (len(results) != 2 or not all(r["usable"] for _, r in results))):
                reason = {"human": "Caller requested a human", "locked_out": "Identity verification required"}.get(issue, "Policy or capacity unavailable")
                self.store.queue(db, call_id, body, {"reason": reason, "issue": issue.replace("_", " ")})
                reply = "Your request is waiting for a dispatcher. I’ll show you when someone accepts."
            elif results:
                policy, capacity = [r["value"] for _, r in results]
                body["status"] = "draft"
                body["draft"] = {"id": secrets.token_urlsafe(16), "issue": issue.replace("_", " "),
                                 "window": capacity["availability"], "expires": time.time() + 180,
                                 "policy": policy["rule"], "evidence": [r["evidence"]["task_handle"] for _, r in results]}
                self.store.event(db, call_id, "proposal.created", draft_id=body["draft"]["id"])
                reply = f"I can offer {capacity['availability']} in the demo schedule. Would you like a dispatcher to review that window?"
            else:
                if old:
                    self.store.event(db, call_id, "proposal.withdrawn", draft_id=old["id"])
                reply = "Could you tell me whether the issue involves water, heating, or access? You can also ask for a dispatcher."
            body["turns"].append({"role": "agent", "text": reply})

        return self.write(call_id, token, request, fingerprint, change)

    def confirm(self, call_id, token, request):
        fingerprint, current = self.preflight(call_id, token, request)
        if fingerprint is None:
            return current

        def change(db, body):
            proposal = body.get("draft")
            if body["status"] != "draft" or not proposal or proposal["id"] != request.draft_id or proposal["expires"] < time.time():
                raise CallError(409, "That proposed window has changed or expired.")
            self.store.event(db, call_id, "proposal.confirmed", draft_id=proposal["id"], channel="explicit-ui")
            self.store.queue(db, call_id, body, {**proposal, "reason": "Caller confirmed proposed window"})
            body["turns"].append({"role": "agent", "text": "You’re in the dispatcher queue. Keep this call open to connect."})

        return self.write(call_id, token, request, fingerprint, change)
