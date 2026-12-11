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
short_description: On-device voice intake with a live dispatcher handoff
---

# SunoSentry

Start a call, describe a fictional maintenance issue, and open the private
dispatcher link in another browser. Confirm a proposed window or ask for a
dispatcher. The dispatcher can review the case, accept it, and join live audio.

Open the Space directly in a browser tab for microphone access. Inference uses
open Whisper, Qwen3 and Kokoro models in the caller’s browser. First use downloads
model weights, and service windows are simulated. Demo call state is temporary
and can be cleared by a Space restart.
