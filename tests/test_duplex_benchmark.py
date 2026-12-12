import struct
import wave

import pytest

from evals.duplex_benchmark import FRAME, RATE, first_speech, read_input, summary


def write_pcm(path, values, rate=RATE):
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        out.writeframes(struct.pack(f"<{len(values)}h", *values))


def test_input_ignores_trailing_silence(tmp_path):
    audio = tmp_path / "synthetic.wav"
    write_pcm(audio, [0] * FRAME + [5000] * FRAME + [0] * FRAME)
    frames, first, last = read_input(audio)
    assert (first, last, len(frames)) == (1, 1, 2)


def test_input_rejects_silence_and_wrong_sample_rate(tmp_path):
    audio = tmp_path / "synthetic.wav"
    write_pcm(audio, [0] * FRAME)
    with pytest.raises(ValueError, match="no detected"):
        read_input(audio)
    write_pcm(audio, [5000] * FRAME, 16000)
    with pytest.raises(ValueError, match="24 kHz"):
        read_input(audio)


def test_latency_rejects_early_and_isolated_frames():
    events = [(1, .1, .1), (2, .2, .1), (4, .4, .1), (5, .5, 0),
              (6, .6, .1), (8, .8, .1), (9, .9, .1)]
    assert first_speech(events, 3) == .8
    assert first_speech(events, 9) is None
    assert summary([]) == {"n": 0, "p50": None, "p95": None}
    assert summary([4, 1, 3, 2]) == {"n": 4, "p50": 2.5, "p95": 4}
