"""Keep the synthetic writing benchmark balanced and its annotations verifiable."""

import json
import re
from collections import Counter
from pathlib import Path

from benchmarks.compare_writing import score, summarize
from local_flow.polish.s1_mini import MAX_CHUNK_BYTES, has_protected_speech

CORPUS = Path(__file__).resolve().parents[1] / "benchmarks" / "dictation_polish.jsonl"
CATEGORIES = {"plain", "correction", "numbers", "technical", "email", "fillers"}


def test_polish_corpus_is_balanced_and_can_exercise_both_models():
    cases = [json.loads(line) for line in CORPUS.read_text(encoding="utf-8").splitlines()]
    assert Counter(case["category"] for case in cases) == dict.fromkeys(CATEGORIES, 4)
    assert len({case["id"] for case in cases}) == len(cases)
    assert len({case["raw"] for case in cases}) == len(cases)
    for case in cases:
        raw, expected = case["raw"], case["expected"]
        assert raw.strip() and expected.strip(), case["id"]
        assert len(raw.encode("utf-8")) <= MAX_CHUNK_BYTES, case["id"]
        assert not has_protected_speech(raw, {}), case["id"]
        if case["category"] == "email":
            assert len(expected.split("\n\n")) == 3, case["id"]
        for term in case["required"]:
            assert term and term in raw and term in expected, case["id"]
        for phrase in case["forbidden"]:
            pattern = re.compile(rf"(?<!\w){re.escape(phrase)}(?!\w)", re.IGNORECASE)
            assert pattern.search(raw) and not pattern.search(expected), case["id"]


def test_score_detects_path_changes_even_when_words_match():
    case = {"expected": "Open ../src.", "required": ["../src"], "forbidden": ["um"]}
    changed = score(case, "Open /src.")
    assert changed["word_edits"] == 0
    assert not changed["exact"]
    assert changed["missing"] == ["../src"]
    assert score(case, "Um open ../src.")["forbidden"] == ["um"]
    assert score(case, "Open ../src.")["exact"]


def test_summary_times_repeats_and_scores_each_case_once():
    case = {"expected": "Hello.", "required": [], "forbidden": []}
    rows = [
        {
            "id": "test", "run": run, "ms": ms, "route": "S1-mini", "output": output,
            **score(case, output),
        }
        for run, ms, output in [(1, 42, "Hello."), (2, 32, "Hello"), (3, 100, "Hello.")]
    ]
    summary = summarize(rows)
    assert summary["median_ms"] == 42 and summary["p95_ms"] == 100
    assert summary["calls"] == 3
    assert summary["cases"] == summary["exact"] == summary["unstable_cases"] == 1
    assert summary["routes"] == {"S1-mini": 1}
