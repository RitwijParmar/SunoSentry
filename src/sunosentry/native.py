"""Optional loopback-only LiquidAudio shadow. No credentials, tools, or call context."""

import base64
import json
import time
from threading import Lock

import httpx
import numpy as np

from .voice import wav_bytes

_native = Lock()


def generate(audio: bytes, port: int = 8492):
    request = {
        "model": "",
        "stream": True,
        "max_tokens": 256,
        "reset_context": True,
        "messages": [
            {"role": "system", "content": "Respond with interleaved text and audio."},
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_audio",
                        "input_audio": {"format": "wav", "data": base64.b64encode(audio).decode()},
                    }
                ],
            },
        ],
    }
    if not _native.acquire(blocking=False):
        raise RuntimeError("Native model already in use")
    try:
        start = time.monotonic()
        first = None
        words = []
        frames = []
        with httpx.stream(
            "POST",
            f"http://127.0.0.1:{port}/v1/chat/completions",
            json=request,
            timeout=25,
            trust_env=False,
        ) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if time.monotonic() - start > 60:
                    raise TimeoutError("Native generation timed out")
                if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                    continue
                item = json.loads(line[5:])
                delta = item["choices"][0]["delta"]
                if delta.get("content"):
                    words.append(delta["content"])
                if delta.get("audio_chunk"):
                    f = np.frombuffer(base64.b64decode(delta["audio_chunk"]["data"]), dtype="<f4")
                    if f.size:
                        if first is None:
                            first = round(1000 * (time.monotonic() - start))
                        frames.append(f)
        if not frames:
            raise RuntimeError("Model returned no audio")
        pcm = np.concatenate(frames)
        return {
            "text": "".join(words),
            "first_chunk_ms": first,
            "total_ms": round(1000 * (time.monotonic() - start)),
            "audio_seconds": round(len(pcm) / 24000, 3),
            "rms": round(float(np.sqrt(np.mean(pcm**2))), 4),
        }, wav_bytes(pcm, 24000)
    finally:
        _native.release()
