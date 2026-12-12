# SunoSentry · Voice dispatch for maintenance teams

**[Open the voice desk](https://ritwijar-sunosentry-voice-dispatch.hf.space/desk)** · [Configure a workspace](https://ritwijar-sunosentry-voice-dispatch.hf.space/settings) · [Compare voices](https://ritwijar-sunosentry-voice-dispatch.hf.space/lab) · [Deployment and evidence](docs/desk-v2.md)

A tenant says, “Water is leaking under my kitchen sink.” Halfway through the response they correct themselves: “Actually, in the bathroom.” SunoSentry interrupts playback, replaces the old proposal and asks again. The operator receives the corrected brief only after the tenant confirms. A handoff isn't complete just because the operator clicked Accept.

![The caller workspace](docs/screens/caller.png)

## Configure a workspace

In **Settings**, assign a name, greeting, English voice and theme, then route a water leak to Facilities with **Team review**. Click **Check route**, publish, and start a new request. The dispatcher receives a brief immediately, without a time proposal. Existing calls keep their original settings. Export a profile file to reuse the configuration. See the [design rationale, controls and rollout guide](docs/workspace-design.md).

![Workspace editor and routing preview](docs/screens/settings.png)

## Test a handoff in two browsers

1. With the default **Offer a time** rule, start a voice call or type the example above. Correct the location and say **yes please** or press **Send for review**.
2. Open the private dispatch link on a second browser. Accept, then **Join audio** on both sides with headphones. Try declining instead to test retry or a follow-up request.
3. Speak on both sides. The desk distinguishes accepted, transport connected and incoming sound reported by both browsers. Mark resolved and open **Call history** in the caller tab. Inspect the policy evidence or export the event log.
4. In **Voice lab**, play “Human request.” Listen to what a direct speech model says without tools, then compare what the controlled workflow actually did.

Use fictional details only. Availability is illustrative. Follow-ups create work items, not phone calls. No technician, emergency service or telephone network is contacted. Browser microphone access requires a secure context. Open the direct link, not an embedded preview.

## Architecture

```mermaid
flowchart TD
  W["Personal or shared profile · validate → publish"] -->|immutable snapshot| C
  A["Browser mic · 80 ms PCM + interruption control"] --> B["Streaming Zipformer · partial and final text"]
  B --> C["Intake supervisor · risk and consent first"]
  C -->|unclear issue| D["BGE Small · similarity + margin"]
  D -->|borderline| E["DeBERTa NLI · veto or abstain"]
  D -->|strong match| F["Policy specialist"]
  E -->|supported| F
  C -->|clear repair| F
  F -->|typed policy decision| G["Scheduling specialist"]
  F & G --> M["Supervised MCP stdio · two signed read-only tools"]
  G --> I["Draft + expiry · confirmation bound to version"]
  C -->|hazard / person / identity / team review| J["Operator inbox · exclusive claim lease"]
  I -->|explicit consent| J
  C --> K["Kokoro audio · interruptible sentence playback"]
  I & J --> L["SQLite or PostgreSQL · state + events in one transaction"]
  J --> N["Direct WebRTC or LiveKit · two receiver reports"]
  L --> O["Call history · tool proofs + browser timings"]
```

Specialists are bounded software components, not separate autonomous LLMs. The supervised MCP subprocess performs read-only policy and **simulated** capacity lookups. The voice model cannot issue tool calls, authorize a booking or resolve a case. An uncertain classifier abstains. The independent native speech model runs only in a comparison harness.

![Dispatcher after remote audio arrived](docs/screens/connected.png)

## What was measured

| Experiment | Evidence | Scope |
| --- | --- | --- |
| MCP process reuse | Median **818.29 → 11.00 ms** across 15 paired local trials | HTTP text turn to draft, both verified tool results; not voice latency. [Raw timings](evals/transport_results.json) |
| Voice comparison | 8 generated prompts, 16 playable outputs | Controlled pipeline vs Liquid LFM2.5 Audio on Apple M3. [Recorded outputs](web/lab/results.json); not a general accuracy estimate. |
| Workspace behavior | 5 screens × 6 viewport widths, 4 voice previews | Configuration round trip, routing, isolation and restore in [Chrome](evals/workspace_ui.py). Not a cross-device compatibility test. |
| Browser handoff | Spoken correction, consent, remote playback and resolution | Two Chrome contexts with generated mic input. [Reproduce](evals/browser_handoff.py) · [Trace screenshot](docs/screens/trace.png) |

The [legacy text harness](evals/voiceops_benchmark.py), earlier Cloud Run notes and historical videos describe a different engine. Its repeated synthetic cases are **not** voice calls or performance evidence for this version.

## Run locally

From the repository root with Python 3.11 or 3.12:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
python -m sunosentry.bundle
uvicorn sunosentry.product:create_app --factory --port 8080 --ws-max-size 32768
```

Open [localhost:8080/desk](http://localhost:8080/desk). Model setup downloads about 340 MB once. Inference uses local CPU, not a metered model API. Set `SUNOSENTRY_VOICE=off` for text-only rules. Run `pytest -q` for the offline suite. See [operations, limitations and benchmark methodology](docs/desk-v2.md) for staff access, LiveKit, PostgreSQL, model versions and privacy.
