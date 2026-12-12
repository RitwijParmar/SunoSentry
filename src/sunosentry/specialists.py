"""One capability per specialist. Passing evidence, not a transcript, gates planning."""

from dataclasses import dataclass
from time import perf_counter
from typing import Literal

from .telemetry import tracer


@dataclass(frozen=True)
class PolicyDecision:
    issue: Literal["water_leak", "no_heat"]
    priority: Literal["priority", "standard"]
    instruction: str
    task: str


class PolicyAgent:
    tool = "dispatch_policy"

    def decide(self, issue, record):
        if issue not in {"water_leak", "no_heat"}:
            return None
        result = record(self.tool, {"issue_type": issue})
        value = result.get("value", {})
        if not (
            result["usable"]
            and value.get("issue_type") == issue
            and value.get("urgency") in {"priority", "standard"}
            and isinstance(value.get("rule"), str)
            and 0 < len(value["rule"]) <= 300
        ):
            result["usable"] = False
            return None
        return PolicyDecision(issue, value["urgency"], value["rule"], result["task_handle"])


class SchedulingAgent:
    tool = "capacity_evidence"

    def propose(self, decision: PolicyDecision, record):
        result = record(self.tool, {"urgency": decision.priority})
        value = result.get("value", {})
        if not (
            result["usable"]
            and value.get("source") == "simulated_capacity_service"
            and value.get("availability") in {"Today, 2:00–4:00 PM", "Tomorrow, 9:00–11:00 AM"}
        ):
            result["usable"] = False
            return None
        return value["availability"]


class Coordinator:
    def __init__(self, boundary):
        self.boundary = boundary
        self.policy = PolicyAgent()
        self.scheduler = SchedulingAgent()

    def plan(self, call_id, issue):
        records = []

        def record(tool, args):
            start = perf_counter()
            with tracer().start_as_current_span("mcp." + tool, record_exception=False) as span:
                result = self.boundary.call(tool, args, trace_id=call_id)
                result["usable"] = bool(
                    isinstance(result.get("value"), dict)
                    and self.boundary.verified(result, tool, args, call_id)
                )
                span.set_attribute("tool.ok", result["usable"])
            result["duration_ms"] = round((perf_counter() - start) * 1000)
            records.append((tool, result))
            return result

        decision = self.policy.decide(issue, record)
        if decision:
            self.scheduler.propose(decision, record)
        return records
