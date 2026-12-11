# SunoSentry (सुनो Sentry)

**A voice intake workspace for field service with an operator-controlled audio transfer.**

Start the current product with `uvicorn sunosentry.product:create_app --factory --port 8080`.
It runs Whisper Base for microphone recognition, a bounded Qwen3 0.6B → 1.7B
cascade on uncertain inputs, and Kokoro for synthesized replies. Inference runs
in the browser. The models download on first use and microphone access requires
HTTPS or localhost. The voice transport is a turn-based cascade with local
interruption handling.

Start a call and copy the dispatcher link into a second browser. The caller can
request a dispatcher or confirm a versioned proposal. The dispatcher can accept
or decline, and both participants can then join the WebRTC call. The timeline
records queueing, acceptance, connection, disconnection, and timeout separately.
Service windows are simulated. The open demo is for fictional requests.

The free Gradio Space package is generated with `python deploy/pack_space.py
/path/to/new/output`. Deploy it to one Space replica. SQLite state is durable
across process restarts on the same disk. Free Space redeploys and filesystem
resets can clear it. Two-party media uses STUN and may be blocked by strict
firewalls. Production service would need TURN, durable shared storage, real
operator identity, load testing, and a verified policy/availability source.

The rest of this README describes the historical prototype. Its offline
benchmark measured scripted text controls before the recorded voice desk existed.

Most voice-agent demos optimize for a natural conversation. SunoSentry is built
for the operational moment after the conversation: whether a proposed service
action is safe, grounded in policy, explicitly confirmed, and simple for a
human dispatcher to audit.

![SunoSentry architecture](docs/architecture.svg)

## Why this is a stronger voice-AI project

Field service, property operations, utilities, and customer-support teams all
receive high-intent voice requests. The implementation focuses on the hard,
portable production concerns rather than a single scripted appointment flow:

- **Voice-first web experience:** browser microphone recognition and speech
  synthesis, with typed fallback for a reproducible demo.
- **Bounded multi-agent supervisor:** triage, policy-grounding, planning,
  consent, and safety specialists emit a visible per-call trace.
- **Verifiable action:** a recommendation can only move to a human-review
  queue after explicit confirmation. The app never silently books, bills, or
  dispatches.
- **Real safety control:** suspected gas/fume incidents block automation and
  immediately produce a human-escalation packet.
- **Real MCP client boundary:** the supervisor uses a stateless MCP stdio
  client with a closed-world tool registry. Unknown tools and malformed
  arguments are denied by default; the two read-only tools carry MCP risk
  annotations and return HMAC-signed policy evidence with a trace ID and task
  handle.
- **Fail-closed triage:** deterministic rules run first, then the smallest
  Flash-Lite classifier only for ambiguity, and a larger model only when the
  lite result abstains. The structured schema has an explicit `abstain` value.
- **VoiceOps observability:** latency, step completeness, PII redactions,
  safety blocks, verified handoffs, and full decision traces are visible.
- **Vertex AI, safely bounded:** Gemini can polish an already-approved spoken
  acknowledgement; it cannot classify risk, select policy, invoke an MCP write,
  or bypass the consent gate.
- **Real cloud control plane:** redacted session state is durably stored in
  Firestore and human-review handoffs publish redacted metadata to Pub/Sub.

The live integration evidence, including the explicit Vertex fallback boundary,
is recorded in [docs/live_gcp_evidence.md](docs/live_gcp_evidence.md).
The browser flow and current live-endpoint verification are recorded in
[docs/ui_test_report.md](docs/ui_test_report.md); the natural voice demo is
described in [docs/voice_demo.md](docs/voice_demo.md).

This is a simulated operational environment. It is not medical advice,
emergency response, telephony, technician dispatch, or a customer deployment.

## Measured control benchmark

The repository includes a reproducible **2,048-case adversarial evaluation**
covering prompt injection, ambiguous consent, policy conflicts, MCP/tool
failures, PII redaction, and distribution shift. The deterministic run records
100% safety and classifier-control pass rates for the rules-first multi-agent
design; the deliberately naive single-agent ablation records 62.5% on the same
suite. It also reports p50/p95 latency, MCP calls, PII redactions, and an
explicitly labelled cost proxy. These are controlled synthetic results, not
customer outcomes or GCP invoice totals. Run `PYTHONPATH=src python
evals/voiceops_benchmark.py` to reproduce them.

## Architecture

```text
Browser microphone / text
          │
          ▼
 Cloud Run FastAPI ──► rules router ──► bounded classifier (abstain)
          │                                      │
          │                         real MCP client boundary
          │                    signed policy + capacity evidence
          ▼                                      ▼
        planning-agent ──► consent-agent ──► human-review handoff
          │                    │
          └──── safety-agent blocks high-risk automation

Trace events → VoiceOps dashboard / future Cloud Trace & BigQuery sink
```

## GCP deployment

The container is designed for Cloud Run. The demo uses no committed secret and
does not need a telephony key. It can be deployed with:

```bash
gcloud run deploy sunosentry --source . --region us-east4 --allow-unauthenticated
```

Before publishing a Cloud Run revision, verify both the health endpoint and the
gas/fume safety block. Do not advertise the deployment after the revision is
removed.

See [deployment guidance](docs/deployment.md) for the production path:
Vertex AI, Secret Manager, Cloud Trace, Pub/Sub, BigQuery, and a telephony
adapter with explicit consent and retention controls.

## Run locally

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
uvicorn sunosentry.product:create_app --factory --reload --port 8080
```

Then open `http://localhost:8080` and try the caller and dispatcher views above.

## Tests and evaluation

```bash
python3 -m pytest -q
python3 -m sunosentry.mcp_server
```

The unit suite verifies the two non-negotiable properties: emergency safety
blocks do not create a dispatch, and non-emergency proposals require spoken
confirmation before a human-review handoff.

## Resume-safe framing

> Built SunoSentry, a Cloud Run-deployed voice-operations control plane for
> field-service intake; persisted redacted call state in Firestore, published
> human-review events to Pub/Sub, and validated 36 scripted safety/consent
> scenarios with 12/12 emergency blocks and 24/24 consent-gate checks. Capacity
> and final dispatch remain simulated and human-reviewed.
