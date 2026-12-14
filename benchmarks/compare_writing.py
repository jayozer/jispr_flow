"""Compare local writing models on synthetic English text and verify JiSpr routing."""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import statistics
import tempfile
import time
from collections import Counter
from pathlib import Path

from local_flow.asr.benchmark import _word_error_counts
from local_flow.benchmark_models import _token_count, punctuation_f1
from local_flow.config import Config
from local_flow.llm.lmstudio import LMStudioClient
from local_flow.llm.routing import AutomaticPolishClient
from local_flow.personalization.store import PersonalizationStore
from local_flow.polish.polisher import TranscriptPolisher
from local_flow.polish.prompting import build_polish_messages


def score(case: dict, text: str) -> dict:
    expected = case["expected"]
    edits, words = _word_error_counts(expected, text)
    missing = [term for term in case["required"] if not _token_count(term, text)]
    forbidden = [
        term for term in case["forbidden"]
        if re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.I)
    ]
    return {
        "exact": text.strip() == expected,
        "word_edits": edits,
        "reference_words": words,
        "punctuation_f1": round(punctuation_f1(expected, text), 4),
        "missing": missing,
        "forbidden": forbidden,
        "required_count": len(case["required"]),
    }


def summarize(rows: list[dict]) -> dict:
    # Score the first output once per unique case. Include all runs for latency.
    first = [row for row in rows if row["run"] == 1]
    times = sorted(row["ms"] for row in rows)
    return {
        "calls": len(times),
        "median_ms": round(statistics.median(times), 2),
        "p95_ms": times[math.ceil(len(times) * 0.95) - 1],
        "cases": len(first),
        "exact": sum(row["exact"] for row in first),
        "words_match": sum(row["word_edits"] == 0 for row in first),
        "word_edits": sum(row["word_edits"] for row in first),
        "reference_words": sum(row["reference_words"] for row in first),
        "punctuation_f1": round(statistics.mean(row["punctuation_f1"] for row in first), 3),
        "missing": sum(len(row["missing"]) for row in first),
        "required_count": sum(row["required_count"] for row in first),
        "forbidden_cases": sum(bool(row["forbidden"]) for row in first),
        "routes": dict(Counter(row["route"] for row in first)),
        "unstable_cases": sum(
            len({item["output"] for item in rows if item["id"] == row["id"]}) > 1
            for row in first
        ),
    }


def compare(cases, normalizer, rewrite, store, runs, output):
    """Measure the two native protocols, then the guarded production cleanup paths."""
    automatic = AutomaticPolishClient(normalizer, rewrite)
    paths = {
        name: TranscriptPolisher(client, store, language="en")
        for name, client in (
            ("rules", None), ("s1", normalizer), ("qwen", rewrite), ("auto", automatic)
        )
    }
    rows = []
    report = {
        "normalizer": normalizer.model, "rewrite": rewrite.model, "runs": runs, "rows": rows
    }

    def request(case, path, run):
        raw = case["raw"]
        style = "email" if case["category"] == "email" else "default"
        _, rules = store.style_rules(style)
        start = time.perf_counter()
        warnings = []
        if path == "direct_s1":
            text = normalizer.normalize_transcript(raw, style=style)
            route = normalizer.model
        elif path == "direct_qwen":
            messages = build_polish_messages(raw, style_name=style, style_rules=rules)
            text = rewrite.chat(messages, temperature=0, max_tokens=256)
            route = rewrite.model
        else:
            result = paths[path].polish(raw, style=style)
            text, route, warnings = result.polished, result.route, result.warnings
        ms = round(1000 * (time.perf_counter() - start), 2)
        if run:
            rows.append({
                "id": case["id"], "category": case["category"], "path": path,
                "run": run, "ms": ms, "output": text, "route": route,
                "warnings": warnings, **score(case, text),
            })

    direct = ["direct_s1", "direct_qwen"]
    for path in direct:
        request({"raw": "please call me after lunch", "category": "plain"}, path, 0)
    for run in range(1, runs + 1):
        order = random.Random(300 + run).sample(cases, len(cases))
        for idx, case in enumerate(order):
            for path in (direct if (idx + run) % 2 else direct[::-1]):
                request(case, path, run)
        print(f"Finished paired round {run} of {runs}", flush=True)
    for case in cases:
        for path in paths:
            request(case, path, 1)
    report["summary"] = {
        path: summarize([row for row in rows if row["path"] == path])
        for path in [*direct, *paths]
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report["summary"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--output", type=Path, default=Path("benchmarks/private/writing.json"))
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    corpus = Path(__file__).with_name("dictation_polish.jsonl")
    cases = [json.loads(line) for line in corpus.read_text(encoding="utf-8").splitlines()]
    # No config discovery, private vocabulary, field context, history or audio.
    with tempfile.TemporaryDirectory() as directory:
        cfg = Config(data_dir=Path(directory))
        store = PersonalizationStore(cfg.data_dir)
        s1 = LMStudioClient(model=cfg.normalizer_model)
        qwen = LMStudioClient(model=cfg.rewrite_model)
        try:
            print(json.dumps(compare(cases, s1, qwen, store, args.runs, args.output), indent=2))
        finally:
            s1.close()
            qwen.close()


if __name__ == "__main__":
    main()
