---
title: SunoSentry Voice Dispatch
emoji: 🎙️
colorFrom: green
colorTo: gray
sdk: gradio
python_version: "3.11"
app_file: app.py
base_path: /desk
fullWidth: true
short_description: Configurable voice desk, dispatch inbox and call history
---

# SunoSentry

[Personalize the workspace](https://ritwijar-sunosentry-voice-dispatch.hf.space/settings) with a name, voice, greeting, theme, queues, priorities and response targets. Check a route before publishing. Export the profile to keep it across resets. The public Space uses browser-specific workspaces, not shared staff accounts.

Start a call, describe a fictional maintenance issue, and open the private
dispatcher link in another browser. Confirm a proposed window or ask for a
dispatcher. The dispatcher can review the case, accept it, and join live audio.

Open /desk directly over HTTPS for microphone permission. Zipformer, BGE Small and
Kokoro run on the server CPU. Live microphone audio is not written to disk by
the intake app. Call transcripts and events expire after one hour or a reset.
The optional Gradio upload lab is a separate service; use synthetic audio only.
The voice comparison at /lab replays generated samples, including LiquidAI
LFM2.5-Audio-1.5B. No bookings or real callbacks are made. Direct WebRTC
may need an external TURN server on restrictive networks.
