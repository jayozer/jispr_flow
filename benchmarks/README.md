# Private model benchmark

JiSpr's real-voice benchmark is deliberately local. Put audio, manifests,
frozen transcripts, blind reviews, and raw reports under `benchmarks/private/`;
Git ignores that directory.

## Automatic writing comparison

To repeat the text-only benchmark, load `s1-mini-mlx` (MLX 8-bit) and
`qwen/qwen4-35b-a3b` (GGUF Q4_K_M) in LM Studio with 4,096 tokens of context
each. Start its local server at `http://localhost:1234/v1`. From the repository
root, run the following command.

```bash
uv run --no-sync python -m benchmarks.compare_writing --runs 3
```

The script uses [24 synthetic English transcripts](dictation_polish.jsonl)
and an empty temporary vocabulary. It skips settings discovery, history,
microphone access, speech recognition and insertion. The default report
`benchmarks/private/writing.json` includes outputs, timings, warnings and
writing routes. The script leaves model loading and unloading to LM Studio.

### Local results on December 14, 2026

On an M5 Max with 128 GB of unified memory, S1-mini took 7.1 seconds to
load and Qwen4 took 7.9 seconds. Both stayed loaded for the timed tests.
The table shows warm cleanup time in milliseconds. P95 is the 95th percentile.

| Test | Median | P95 | Exact matches | Protected terms kept |
|---|---:|---:|---:|---:|
| S1-mini on raw transcripts | 38.15 | 64.14 | 22/24 | 30/31 |
| Qwen4 on raw transcripts | 236.99 | 467.29 | 16/24 | 31/31 |
| JiSpr rules only | 0.05 | 0.15 | 2/24 | 31/31 |
| JiSpr with S1-mini | 36.75 | 55.09 | 22/24 | 31/31 |
| JiSpr with Qwen4 | 211.77 | 354.97 | 21/24 | 31/31 |
| JiSpr with automatic routing | 33.94 | 248.55 | 23/24 | 31/31 |

- **Direct comparison.** Each model received one warmup and three shuffled
  rounds with alternating request order, giving 72 timed calls per model.
  Both used temperature zero. S1-mini used its normalization prompt and
  Qwen4 used JiSpr's cleanup prompt with reasoning disabled. Each model
  returned identical results across the three rounds.
- **JiSpr comparison.** Each of the four modes ran once per example through
  the production polisher with English and medium cleanup. S1-mini received
  raw input. Qwen4 received rules-cleaned text at temperature 0.2. The four
  email examples used email style. The remaining examples used default style,
  four each for plain speech, corrections, numbers, technical text and fillers.
- **Scoring.** The first output for each example counts once. Exact matches
  include case, punctuation and internal line breaks after trimming outer
  whitespace. Protected terms are checked separately because ordinary word
  scoring can miss path changes. One acceptable phrasing can differ from the
  reference. This small sample measures English cleanup only.

Automatic routing accepted 19 S1-mini outputs and four Qwen4 email outputs.
On the remaining example S1-mini changed `../src` to `/src`. JiSpr rejected
the change and kept the correct path using rules. The resulting sentence
lacked the initial capital and final period. Treat the small median difference
between S1-mini and automatic routing as run-to-run variation. Qwen4's longer
calls are visible at P95.

## Corpus

Create 24 English recordings: six general dictations, six proper-name/technical
samples, six filler/punctuation/self-correction samples, and six samples rich
in exact numbers, URLs, paths, identifiers, or code. Add eight multilingual
recordings (licensed public Spanish speech is the fallback).

Copy `corpus.example.jsonl` to `benchmarks/private/corpus.jsonl`. Each line is:

```json
{"id":"unique-id","audio":"audio/file.wav","language":"en","verbatim":"exact spoken words including fillers","intended":"desired final text","category":"general|names|fillers|protected","proper_names":["JiSpr Flow"],"protected_tokens":["3.14"],"fillers":["um"]}
```

## Stage 1: freeze Parakeet v3 and compare polishers

To compare local rules and the S1-mini completion path, load S1-mini in LM
Studio and use its exact model ID. Rules alone require no server. Non-streaming
cases report total latency and leave time to first token empty. The report
separates rules fallbacks from completed model calls. Check number and path
multiplicity, capitalization and punctuation placement when reviewing examples.

```bash
uv run local-flow benchmark-models benchmarks/private/corpus.jsonl \
  --output benchmarks/private/rules-and-s1 \
  --polisher rules --polisher s1-mini-mlx --runs 3
```

For a separate comparison of streaming chat models, load the three Q4 GGUFs
in LM Studio and use their exact `/v1/models` IDs.

```bash
uv run local-flow benchmark-models benchmarks/private/corpus.jsonl \
  --output benchmarks/private/parakeet-v3 \
  --polisher gemma-4-26B-A4B-it-UD-Q4_K_M.gguf \
  --polisher Qwen3.5-35B-A3B-Q4_K_M.gguf \
  --polisher Qwen3.5-9B-Q4_K_M.gguf --runs 3
```

The command writes `frozen-asr.jsonl`, `model-benchmark.json`, and a blinded
`blind-review.jsonl`. Inspect every blind output and set
`material_meaning_change` and `hallucination` to `false` or `true`; leaving
either null makes that model ineligible. Apply the completed review to the
saved report without retranscribing or re-polishing:

```bash
uv run local-flow benchmark-models benchmarks/private/corpus.jsonl \
  --output benchmarks/private/parakeet-reviewed \
  --benchmark-report benchmarks/private/parakeet-v3/model-benchmark.json \
  --reviews benchmarks/private/parakeet-v3/blind-review.jsonl
```

## Stage 2: ASR comparison

Run the same corpus with Whisper Turbo and only the winning LM Studio model:

```bash
uv run local-flow benchmark-models benchmarks/private/corpus.jsonl \
  --output benchmarks/private/whisper-turbo \
  --asr-backend mlx-whisper \
  --asr-model mlx-community/whisper-large-v3-turbo \
  --language auto --polisher WINNING_LM_STUDIO_MODEL_ID
```

Publish only aggregate, redacted results. Never commit voice recordings,
verbatim private speech, dictionaries, or blind-review text.
