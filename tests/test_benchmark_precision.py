"""Benchmark the real local cleanup protocol using frozen, synthetic speech."""

import json

import httpx
import pytest

from local_flow.benchmark_models import (
    CorpusCase,
    FrozenTranscript,
    _ratio,
    apply_reviews,
    benchmark_polishers,
    filler_removal_rate,
    punctuation_f1,
)
from local_flow.llm.lmstudio import LMStudioClient, StreamResult
from local_flow.personalization.store import PersonalizationStore


@pytest.mark.parametrize(
    ("term", "text", "expected"),
    [
        ("42", "Pay 420.", 0),
        ("42", "Pay 42.5.", 0),
        ("42", "At 12:42.", 0),
        ("42", "Pay 42.", 1),
        ("42", "Pay $42.", 0),
        ("$42", "Pay $42.", 1),
        ("3.14", "3.140", 0),
        ("3.14", "3.14.", 1),
        ("dev", "developer", 0),
        ("example.net", "sub.example.net", 0),
        ("example.net", "example.net/x", 0),
        ("./test.sh", "Now run ./test.sh.", 1),
        ("JiSpr Flow", "JISPR FLOW", 0),
    ],
)
def test_exact_terms_require_boundaries(term, text, expected):
    assert _ratio([term], text) == expected


def test_multiplicity_and_punctuation_positions():
    assert _ratio(["42", "42"], "42") == 0.5
    assert filler_removal_rate(["um", "um"], "Um, yes.") == 0.5
    assert punctuation_f1("one, two three", "one two, three") == 0
    assert punctuation_f1("one, two three.", "one two, three.") == 0.5
    assert punctuation_f1("one, two three.", "One, two three.") == 1


def benchmark(tmp_path, models, factory, language="en", level="medium"):
    case = CorpusCase(
        "test",
        "unused.wav",
        language,
        "um pay 42",
        "Pay 42.",
        "protected",
        [],
        ["42"],
        ["um"],
    )
    row = FrozenTranscript(case.id, case.audio, case.language, case.verbatim, 0.2, 3, 0)
    return benchmark_polishers(
        [case],
        [row],
        models,
        factory,
        PersonalizationStore(tmp_path),
        cleanup_level=level,
        style="default",
        system_prompt="",
        runs=2,
    )


def reviewed(report):
    return apply_reviews(
        report,
        [
            {**item, "hallucination": False, "material_meaning_change": False}
            for item in report["blind_reviews"]
        ],
    )


def test_rules_and_s1_use_nonstreaming_protocol_and_no_fake_ttft(tmp_path):
    requests = []

    def transport(request):
        requests.append(request)
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "text": "Pay 42."}]})

    def factory(model):
        assert model == "s1-mini"
        return LMStudioClient(model=model, transport=httpx.MockTransport(transport))

    report = benchmark(tmp_path, ["rules", "s1-mini"], factory)
    rules, s1 = report["results"]
    assert len(requests) == 2
    assert requests[0].url.path == "/v1/completions"
    assert "um pay 42" in json.loads(requests[0].content)["prompt"]
    assert rules["final"] == "pay 42"
    assert s1["final"] == "Pay 42."
    assert rules["polish_mode"] == "rules"
    assert s1["polish_mode"] == "completion"
    assert rules["first_token_s"] == s1["first_token_s"] == []
    assert all(row["median_first_token_s"] is None for row in report["aggregates"])
    assert len(s1["polish_total_s"]) == len(rules["polish_total_s"]) == 2


def test_unexercised_model_cannot_win_on_fallback_latency(tmp_path):
    def factory(model):
        def unexpected_request(request):
            pytest.fail("S1-mini should not process non-English recordings")

        return LMStudioClient(model=model, transport=httpx.MockTransport(unexpected_request))

    report = benchmark(tmp_path, ["s1-mini"], factory, language="de")
    assert report["results"][0]["polish_mode"] == "rules"
    assert report["results"][0]["final"] == "um pay 42"
    assert reviewed(report)["recommendation"] is None


def test_corruption_gate_rejects_superset_number(tmp_path):
    class Client:
        def __init__(self, model):
            self.model = model

        def chat_stream(self, messages):
            return StreamResult("Pay 420.", 0.01, 0.02)

        def close(self):
            pass

    report = benchmark(tmp_path, ["model"], Client)
    assert report["results"][0]["protected_corruption"]
    assert report["aggregates"][0]["protected_token_accuracy"] == 0
    assert reviewed(report)["recommendation"] is None


@pytest.mark.parametrize(("quality", "winner"), [(0.98, "fast"), (0.979, "accurate")])
def test_speed_tiebreak_includes_exact_two_point_margin(quality, winner):
    rows = [
        {"model": name, "blind_id": name, "protected_corruption": False}
        for name in ("fast", "accurate")
    ]
    report = {
        "results": rows,
        "blind_reviews": [{"blind_id": row["blind_id"]} for row in rows],
        "aggregates": [
            {"model": "fast", "quality_score": quality, "median_polish_total_s": 0.1},
            {"model": "accurate", "quality_score": 1.0, "median_polish_total_s": 0.5},
        ],
    }
    assert reviewed(report)["recommendation"] == winner
