"""Pinned, digest-checked model assets. Never deserialize unverified downloads."""

import hashlib
import os
import shutil
import tempfile
import urllib.request
from functools import lru_cache
from pathlib import Path

ASR = "https://huggingface.co/csukuangfj/sherpa-onnx-streaming-zipformer-en-2023-06-26/resolve/672fbf1b30579d6585301139bb363f42a0ad4a24/"
TTS = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
BGE = "https://huggingface.co/Xenova/bge-small-en-v1.5/resolve/ea104dacec62c0de699686887e3f920caeb4f3e3/"
SUFFIX = "-epoch-99-avg-1-chunk-16-left-128.int8.onnx"
NLI = "https://huggingface.co/Xenova/nli-deberta-v3-xsmall/resolve/2a4f614a701367a02d51389039afc998faeda637/"
FILES = {
    "nli": (
        NLI + "onnx/model_quantized.onnx",
        "3fac2500c45c75af42c7711de0d1b93d59577456100208be0dc1f9e8811946b6",
    ),
    "nli_tokens": (
        NLI + "tokenizer.json",
        "a86f883318afa11c8c10466f1bf4efaeb6ded28a52cbe57217a8fa0d0a2a87df",
    ),
    "encoder": (
        ASR + "encoder" + SUFFIX,
        "563fde436d16cf7607cf408cd6b30909819d03162652ef389c2450ced3f45ac1",
    ),
    "decoder": (
        ASR + "decoder" + SUFFIX,
        "98da299f471e38bb4e1a8df579b8cc9122d6039576a77e357b3c60f17dd83b02",
    ),
    "joiner": (
        ASR + "joiner" + SUFFIX,
        "d944208d660d67c8d72cd2acaeac971fa5ceb8c80e76c1968148846fedd6e297",
    ),
    "tokens": (
        ASR + "tokens.txt",
        "49e3c2646595fd907228b3c6787069658f67b17377c60aeb8619c4551b2316fb",
    ),
    "kokoro": (
        TTS + "kokoro-v1.0.int8.onnx",
        "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb",
    ),
    "voices": (
        TTS + "voices-v1.0.bin",
        "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
    ),
    "bge": (
        BGE + "onnx/model_quantized.onnx",
        "6c9c6101a956d62dfb5e7190c538226c0c5bb9cb27b651234b6df063ee7dbfe4",
    ),
    "tokenizer": (
        BGE + "tokenizer.json",
        "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
    ),
}


def checksum(path):
    with path.open("rb") as f:
        digest = hashlib.sha256()
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
        return digest.hexdigest()


@lru_cache
def asset(name):
    url, expected = FILES[name]
    root = Path(os.getenv("SUNOSENTRY_MODEL_DIR", ".data/voice"))
    root.mkdir(parents=True, exist_ok=True)
    path = root / (("nli-" if name.startswith("nli") else "") + url.split("/")[-1])
    if not path.exists():
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            candidate = Path(tmp) / path.name
            with urllib.request.urlopen(url, timeout=45) as src, candidate.open("wb") as out:
                shutil.copyfileobj(src, out)
            if checksum(candidate) != expected:
                raise ValueError(f"Untrusted download: {name}")
            candidate.replace(path)
    if checksum(path) != expected:
        raise ValueError(f"Corrupt model: {name}")
    return str(path)


if __name__ == "__main__":
    for key in FILES:
        print(asset(key))
