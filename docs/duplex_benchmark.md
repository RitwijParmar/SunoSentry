# Streaming speech-to-speech benchmark

This is a synthetic replay of Kyutai's quantized Moshika speech-to-speech model.
It measures the model separately from the desk's Zipformer → rules/BGE/DeBERTa →
Kokoro pipeline. Moshika is not authorized to dispatch anyone, change a proposal,
or call a tool. SunoSentry's policy and human handoff stay on the application side.

## Preflight without a GPU

From the repository root on macOS:

```bash
bench_tmp=$(mktemp -d)
bash evals/make_duplex_fixtures.sh "$bench_tmp/fixtures"
python -m evals.duplex_benchmark --validate-only "$bench_tmp"/fixtures/*.wav
```

The four prompts are fictional. They exercise no heat, a water leak, a human
request, and ambiguous consent. The file hashes in the result identify the
actual audio used. Different macOS releases can synthesize slightly different
voices, even with the same fixture script.

## Approved GPU run

Copy only the replay script and synthetic WAVs to a disposable Linux VM with
a working NVIDIA CUDA driver. Check that the exact SKU and all charges have
been approved before deployment. The replay script does not provision or delete
resources. Use no paid add-ons, keep the model on the instance, and budget time
for result collection and deletion within the approved window.

```bash
nvidia-smi
python3 -m venv .venv
.venv/bin/pip install 'moshi==0.2.13'
timeout 40m .venv/bin/python duplex_benchmark.py --trials 3 fixtures/*.wav > result.json
```

Select a compatible PyTorch CUDA build if the default wheel does not match the
host driver. The run caps fixture count, clip length, and repetitions. The
shell timeout bounds only the inference process. It does not stop the VM or
end provider billing. Copy the result or errors out, destroy the test instance,
then verify that it and any billable attachments no longer exist.

## How to read the result

- Load time includes any uncached download; warm measurements exclude it.
- Model response latency starts at the last 80 ms input frame above the energy
  threshold. It ends at the first of two consecutive voiced output frames
  after that point. Failed detections stay in the rows with a null latency.
- Frame processing includes codec, model, and GPU synchronization time. Frames
  over 80 ms indicate the work did not fit in the nominal audio frame budget.
- Output energy during input is a rough overlap indicator. It does not measure
  interruption handling or dialogue quality.
- Compare browser and GPU routes only using a common client-side playback
  measurement on the same audio. This model-only replay excludes network,
  browser playback, policy execution, and operator media transfer, so it must
  not be reported as end-to-end or compared directly to browser stage metrics.
