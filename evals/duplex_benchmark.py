"""Replay synthetic speech over Moshi's streaming model on a single GPU.

This measures local model/codec latency, not SunoSentry browser or WebRTC latency.
No network listeners, tools, customer data, or infrastructure operations.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import struct
import time
import wave
from pathlib import Path
from statistics import median

MODEL = "kyutai/moshika-pytorch-q8"
REVISION = "79c2f71d93e98f4fac4fba1ceaf8e1901fdae6cc"
RATE = 24_000
FRAME = 1920
FRAME_SECONDS = FRAME / RATE
INPUT_RMS = 0.018
OUTPUT_RMS = 0.012
TAIL = 50
MAX_CASES = 6
MAX_TRIALS = 5


def rms(samples):
    return math.sqrt(sum(sample * sample for sample in samples) / len(samples))


def read_input(path):
    with wave.open(str(path), "rb") as raw:
        if (raw.getnchannels(), raw.getsampwidth(), raw.getframerate()) != (1, 2, RATE):
            raise ValueError(f"{path.name}: expected 24 kHz mono 16-bit PCM WAV")
        length = raw.getnframes()
        if not 1 <= length <= 12 * RATE:
            raise ValueError(f"{path.name}: sample must be nonempty and at most 12 seconds")
        pcm = tuple(value[0] / 32768 for value in struct.iter_unpack("<h", raw.readframes(length)))
    chunks = [pcm[i:i + FRAME] for i in range(0, len(pcm), FRAME)]
    chunks[-1] += (0.0,) * (FRAME - len(chunks[-1]))
    active = [i for i, chunk in enumerate(chunks) if rms(chunk) >= INPUT_RMS]
    if not active:
        raise ValueError(f"{path.name}: no detected input speech")
    return chunks[:active[-1] + 1], active[0], active[-1]


def first_speech(observations, start, threshold=OUTPUT_RMS):
    """Timestamp the first of two adjacent above-threshold decoded frames."""
    previous = None
    for frame, stamp, level in observations:
        if frame < start or level < threshold:
            previous = None
            continue
        if previous is not None and frame == previous[0] + 1:
            return previous[1]
        previous = (frame, stamp)
    return None


def summary(values):
    values = sorted(values)
    if not values:
        return {"n": 0, "p50": None, "p95": None}
    return {"n": len(values), "p50": round(median(values), 2),
            "p95": round(values[math.ceil(0.95 * len(values)) - 1], 2)}


def run(paths, trials):
    import torch
    from moshi.models import LMGen, loaders
    from moshi.run_inference import get_condition_tensors

    if not torch.cuda.is_available():
        raise RuntimeError("This benchmark requires CUDA")
    if torch.cuda.get_device_properties(0).total_memory < 14 * 1024 ** 3:
        raise RuntimeError("This benchmark requires a GPU in the 16 GB VRAM class or larger")
    cases = [(path.stem, *read_input(path)) for path in paths]
    load_started = time.monotonic()
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
    ckpt = loaders.CheckpointInfo.from_hf_repo(MODEL, revision=REVISION)
    codec = ckpt.get_mimi(device="cuda")
    model = ckpt.get_moshi(device="cuda", dtype=dtype)
    conditions = get_condition_tensors(ckpt.model_type, model, batch_size=1, cfg_coef=1.0)
    generator = LMGen(model, cfg_coef=1.0, condition_tensors=conditions,
                      use_sampling=False, **ckpt.lm_gen_config)
    torch.cuda.synchronize()
    load_elapsed = time.monotonic() - load_started
    if codec.sample_rate != RATE or codec.frame_size != FRAME:
        raise RuntimeError("Unexpected model codec framing")

    silence = [0.0] * FRAME

    def replay(chunks, input_start, input_end, *, paced):
        observations, times = [], []
        start = time.monotonic()
        with codec.streaming(1), generator.streaming(1):
            for index, chunk in enumerate(chunks):
                target = start + (index + 1) * FRAME_SECONDS
                if paced:
                    time.sleep(max(0, target - time.monotonic()))
                launched = time.monotonic()
                audio = torch.tensor(chunk, device="cuda", dtype=torch.float32)[None, None]
                codes = codec.encode(audio)
                if index == 0:
                    codec.reset_streaming()
                tokens = generator.step(codes)
                level = None
                if tokens is not None:
                    out = codec.decode(tokens[:, 1:])
                    level = out.float().square().mean().sqrt().item()
                torch.cuda.synchronize()
                finished = time.monotonic()
                times.append((finished - launched) * 1000)
                if level is not None:
                    observations.append((index, finished, level))
        first = first_speech(observations, input_end + 1)
        return {
            "response_detected": first is not None,
            "end_of_input_to_post_turn_voiced_ms": (
                round((first - start - (input_end + 1) * FRAME_SECONDS) * 1000, 2)
                if first is not None else None
            ),
            "voiced_output_during_input_frames": sum(
                input_start <= i <= input_end and level >= OUTPUT_RMS
                for i, _, level in observations
            ),
            "frame_processing_ms": summary(times),
            "frames_over_80_ms": sum(t > FRAME_SECONDS * 1000 for t in times),
            "frames_processed": len(times),
        }

    rows = []
    with torch.inference_mode():
        replay([silence] * 20, 0, 0, paced=False)
        for name, chunks, first, last in cases:
            for trial in range(1, trials + 1):
                result = replay([silence, *chunks, *([silence] * TAIL)], first + 1, last + 1,
                                paced=True)
                rows.append({"case": name, "trial": trial, **result})
    return {
        "benchmark": "isolated_synthetic_duplex_model_replay",
        "model": MODEL, "model_revision": REVISION,
        "moshi_version": importlib.metadata.version("moshi"),
        "device": torch.cuda.get_device_name(0), "dtype": str(dtype),
        "torch_version": torch.__version__, "cuda_version": torch.version.cuda,
        "fixture_sha256": {path.stem: hashlib.sha256(path.read_bytes()).hexdigest()
                           for path in paths},
        "input_rms_threshold": INPUT_RMS, "output_rms_threshold": OUTPUT_RMS,
        "input_frame_ms": FRAME_SECONDS * 1000,
        "load_seconds_including_download": round(load_elapsed, 2),
        "peak_cuda_reserved_bytes": torch.cuda.max_memory_reserved(),
        "response_latency_ms": summary([
            row["end_of_input_to_post_turn_voiced_ms"] for row in rows if row["response_detected"]
        ]),
        "trials": rows,
        "limits": ["Voiced frames are an RMS proxy, not speech recognition or a quality judge.",
                   "This is isolated model timing, not browser playback or live handoff timing.",
                   "No tool execution or customer audio was included."],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav", type=Path, nargs="+")
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--validate-only", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.trials <= MAX_TRIALS or not 1 <= len(args.wav) <= MAX_CASES:
        parser.error(f"use 1–{MAX_CASES} WAVs and 1–{MAX_TRIALS} trials")
    if len({path.stem for path in args.wav}) != len(args.wav):
        parser.error("fixture basenames must be unique")
    if args.validate_only:
        result = {}
        for path in args.wav:
            _, first, last = read_input(path)
            result[path.stem] = {"first_voiced_frame": first, "last_voiced_frame": last}
    else:
        result = run(args.wav, args.trials)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
