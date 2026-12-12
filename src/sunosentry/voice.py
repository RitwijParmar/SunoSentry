"""Shared CPU models. Recognition state belongs to one websocket, never a user pool."""

import io
import threading
import wave
from functools import lru_cache

import numpy as np
import onnxruntime as ort

from .bundle import asset

GREET = "Hi, I'm Mira. What needs fixing today?"
EXAMPLES = {
    "water_leak": [
        "Water is dripping from my ceiling",
        "The kitchen tap won't stop running",
        "A pipe is leaking under the sink",
    ],
    "no_heat": [
        "My radiator has gone cold",
        "The furnace won't turn on",
        "My heating system is broken",
    ],
    "locked_out": [
        "I can't get into my apartment",
        "My front door is jammed",
        "I left my keys inside",
    ],
    "clarify": [
        "When is rent due?",
        "I have a problem with my air conditioner",
        "I am not sure yet",
        "My internet is broken",
    ],
}
_locks = {key: threading.Lock() for key in ("tts", "asr", "embed")}


def session(name):
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    return ort.InferenceSession(
        asset(name), sess_options=options, providers=["CPUExecutionProvider"]
    )


@lru_cache
def recognizer():
    import sherpa_onnx

    return sherpa_onnx.OnlineRecognizer.from_transducer(
        **{k: asset(k) for k in ("tokens", "encoder", "decoder", "joiner")},
        num_threads=2,
        sample_rate=16000,
        enable_endpoint_detection=True,
        rule1_min_trailing_silence=2.4,
        rule2_min_trailing_silence=0.65,
        rule3_min_utterance_length=14,
    )


class Listening:
    def __init__(self):
        with _locks["asr"]:
            self.rec = recognizer()
        self.stream = self.rec.create_stream()
        self.partial = ""

    def read(self, pcm):
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        self.stream.accept_waveform(16000, samples)
        while self.rec.is_ready(self.stream):
            self.rec.decode_stream(self.stream)
        text = self.rec.get_result(self.stream).strip().lower()
        if self.rec.is_endpoint(self.stream):
            self.rec.reset(self.stream)
            self.partial = ""
            if text:
                return {"type": "final", "text": text}
        elif text and text != self.partial:
            self.partial = text
            return {"type": "partial", "text": text}


@lru_cache
def synth():
    from kokoro_onnx import Kokoro

    return Kokoro.from_session(session("kokoro"), asset("voices"))


@lru_cache(maxsize=48)
def _render(text, voice):
    samples, rate = synth().create(
        text.replace("2:00–4:00 PM", "two to four P M"), voice=voice, speed=1.03
    )
    return wav_bytes(samples, rate)


def wav_bytes(samples, rate):
    out = io.BytesIO()
    with wave.open(out, "wb") as writer:
        writer.setparams((1, 2, rate, 0, "NONE", "NONE"))
        writer.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return out.getvalue()


def speak(text, voice="af_heart"):
    with _locks["tts"]:
        return _render(text, voice)


@lru_cache
def encoder():
    from tokenizers import Tokenizer

    tok = Tokenizer.from_file(asset("tokenizer"))
    tok.enable_padding()
    tok.enable_truncation(max_length=128)
    model = session("bge")

    def encode(texts):
        batch = tok.encode_batch(texts)
        feed = {
            name: np.array([getattr(x, field) for x in batch], dtype=np.int64)
            for name, field in [
                ("input_ids", "ids"),
                ("attention_mask", "attention_mask"),
                ("token_type_ids", "type_ids"),
            ]
        }
        vectors = model.run(None, feed)[0][:, 0, :]
        return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)

    pairs = [(label, text) for label, items in EXAMPLES.items() for text in items]
    return encode, [p[0] for p in pairs], encode([p[1] for p in pairs])


@lru_cache
def verifier():
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(asset("nli_tokens"))
    tokenizer.enable_padding()
    tokenizer.enable_truncation(max_length=128)
    return tokenizer, session("nli")


def verify_intent(text, decision):
    """Independent contradiction check. Can veto a request, never propose another."""
    hypotheses = {
        "water_leak": "There is a water leak.",
        "no_heat": "The heating is not working.",
        "locked_out": "I cannot get into my home.",
    }
    proposed = decision["suggestion"]
    if proposed not in hypotheses or decision["similarity"] >= 0.82 and decision["margin"] >= 0.14:
        return decision
    with _locks["embed"]:
        tokenizer, model = verifier()
        ids = tokenizer.encode(text, hypotheses[proposed])
        logits = model.run(
            None,
            {
                "input_ids": np.array([ids.ids], np.int64),
                "attention_mask": np.array([ids.attention_mask], np.int64),
            },
        )[0][0]
    evidence = np.exp(logits - logits.max())
    prob = float(evidence[1] / evidence.sum())
    return {
        **decision,
        "route": "bge-small → deberta",
        "candidate": proposed,
        "entailment": round(prob, 3),
        "suggestion": proposed if prob >= 0.72 else "clarify",
    }


def classify(text):
    """Cosine and margin are NOT probabilities; a suggestion cannot authorize dispatch."""
    with _locks["embed"]:
        encode, labels, vectors = encoder()
        sims = vectors @ encode([text])[0]
    scores = {
        key: max(float(s) for s, label in zip(sims, labels, strict=True) if label == key)
        for key in EXAMPLES
    }
    first, second = sorted(scores, key=scores.get, reverse=True)[:2]
    margin = scores[first] - scores[second]
    return {
        "suggestion": first if scores[first] >= 0.74 and margin >= 0.055 else "clarify",
        "similarity": round(scores[first], 3),
        "margin": round(margin, 3),
    }
