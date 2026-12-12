# Configuring a SunoSentry workspace

[Open Settings](https://ritwijar-sunosentry-voice-dispatch.hf.space/settings) in a full browser window. The public service is a personal workspace for fictional maintenance requests. A new browser profile starts with default settings. No paid services are needed.

## Set up a property

1. Name the workspace, choose an accent, name the assistant, and listen to the four English voice samples. The opening style controls the actual first turn. The audio sample illustrates the voice; the text preview uses your assistant name.
2. Assign each repair to Maintenance, Facilities, Resident services or Front desk. A leak or heating request can either go directly to a reviewer or propose a time **after** policy and capacity checks. No time is booked. Choose a response timeout of 30–600 seconds and decide whether to offer a follow-up work item if nobody answers.
3. In **Caller preview**, select an issue and **Check route**. This runs the assignment function against the draft, without opening a request, contacting the scheduling tool or changing the queue. Safety always routes to Safety at urgent priority. Lockouts require identity review regardless of team. The app does not establish identity.
4. **Publish changes**. New calls snapshot this version, including the voice and time limit. A second editor publishing a stale version gets a conflict instead of overwriting the first edit. Restore any of the last eight revisions into a draft, then publish to roll forward.
5. Use **Export JSON** to save a portable settings file. It includes the current form values, including unpublished changes, not a transcript, history, access key or credential. Treat workspace and assistant names as visible to callers. **Import JSON** validates the profile against the server schema and opens a draft; review it before publishing.

## Operational views

- [Voice desk](https://ritwijar-sunosentry-voice-dispatch.hf.space/desk): speech, messages, interruption, correction and explicit review. A private dispatch link is a bearer credential for one request. Share only with the intended dispatcher.
- [Dispatch](https://ritwijar-sunosentry-voice-dispatch.hf.space/dispatch): live counts, deadline, priority, team and status filters. A dispatcher sees a brief instead of the caller dialogue. Accepting is distinct from joining audio and from both browsers reporting incoming sound. A follow-up is a queue item, not a phone call.
- [Call history](https://ritwijar-sunosentry-voice-dispatch.hf.space/ops): up to 20 recent requests in this tab, 80 recent events per request. Inspect tool evidence and browser-reported audio timing; export events without the dialogue.
- [Voice lab](https://ritwijar-sunosentry-voice-dispatch.hf.space/lab): compare recorded model responses on identical synthetic inputs. The independent model has no authority over routing.

## Why this layout

| Reference | Decision in SunoSentry |
| --- | --- |
| [Amazon Connect queues](https://docs.aws.amazon.com/us_en/connect/latest/adminguide/connect-queues.html) | Treat the destination team and urgency as separate fields. Keep mandatory review rules outside editable configuration. |
| [Intercom inbox setup](https://www.intercom.com/help/en/articles/10223008-setting-up-the-inbox) and [Twilio Flex UI components](https://www.twilio.com/docs/flex/developer/ui/add-components-flex-ui) | Keep the work list and current brief visible together. Put response time on the item, not in a separate analytics page. Collapse to a single column on small screens. |
| [ElevenLabs agent versioning](https://elevenlabs.io/docs/eleven-agents/operate/versioning) | Separate the current published revision from draft edits. Show previews and restore before publishing. |
| [WCAG contrast guidance](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html) | Use dark text on light panels, high-contrast actions, visible keyboard focus, and text labels for state. Motion respects reduced-motion preferences. This is not a full accessibility audit. |

## Access and persistence

**Personal mode:** possession of a random browser-local workspace key grants editing and dispatch within that workspace. The server indexes its hash. Each caller also has a separate per-request key. Protect browser storage, especially on shared computers. Clearing it loses access. Call data expires after an hour; personal profiles expire 30 days after publication or earlier on ephemeral host reset. A profile export does not restore calls.

**Staff mode:** one shared workspace per deployment. Configure distinct operator keys via `SUNOSENTRY_OPERATORS` and a separate `SUNOSENTRY_ADMIN_KEY` through a secret manager. Without the latter the shared profile is read-only. The administrator key unlocks editing, not calls. Queue filters organize work; they do not enforce department-level authorization. Operators can claim unassigned requests across teams. Use a dedicated database per deployment.

**Before handling real customer data:** integrate an identity provider, accountable per-user administration, per-team access policy, durable audited storage, abuse controls and retention/deletion governance. Connect an actual scheduling system with its own authorization and idempotency. Validate audio on the target networks using a relay where needed. See [deployment constraints](desk-v2.md).

## Release verification · December 12, 2026

The [published revision](https://huggingface.co/spaces/ritwijar/SunoSentry-Voice-Dispatch/commit/e48f76469c8ed52613da76b249dd123188a7b0f7) returned version 3.0 with speech input, speech output, routing and MCP evidence ready. Both Chrome workflows below completed on that host. Local automated suite: 41 tests passed. [Phone-width caller](screens/desk-mobile.png) · [Phone-width dispatch](screens/dispatch-mobile.png) · [Settings](screens/settings.png) · [Live trace](screens/trace.png)

One generated-audio run on that revision, in seconds since the call opened (not a service-level objective or a population statistic):

| Elapsed | Observed event |
| ---: | --- |
| 5.58 | Initial speech endpoint |
| 5.63 | First proposal after both tool checks |
| 8.56 | Browser reported reply playback |
| 13.29 | Kitchen proposal replaced with bathroom proposal after correction |
| 19.20 | Playback interrupted |
| 21.39 | Consent and queue entry |
| 22.18 | Dispatcher accepted |
| 22.81 | Transport connected |
| 23.95 | Both receiving browsers reported sound |
| 25.92 | Dispatcher marked the request resolved |

These timestamps include the scripted gaps in generated audio and automated operator actions. They are not human response times. Browser playback events reach the server over the network.

## Reproduce checks

Run `python -m pytest -q` and, with the service running and Chrome installed:

```sh
python evals/workspace_ui.py --url http://127.0.0.1:8080 --shots /tmp/workspace-ui
python evals/browser_handoff.py --url http://127.0.0.1:8080 --voice --shots /tmp/workspace-calls
```

The first check exercises 360, 390, 768, 820, 1042 and 1360 CSS pixel widths, voice sample decoding, export/import, preview, publish, isolation, filters, rollback and call snapshot retention. The second uses generated microphone input in two isolated Chrome profiles on one machine. These checks do not establish customer adoption, speech accuracy across accents or real-world service reliability.
