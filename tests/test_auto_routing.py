"""Per-request model choice and protocol behavior against fake local HTTP."""

from __future__ import annotations

import json
import threading
from unittest.mock import Mock

import httpx
import pytest

from benchmarks.compare_writing import compare
from local_flow.app import _build_polish_chat_client
from local_flow.asr.mock import MockTranscriber
from local_flow.commands.command_mode import CommandMode
from local_flow.config import Config, load_config_snapshot
from local_flow.context.field_text import FieldContext
from local_flow.context.router import ResolvedContext
from local_flow.errors import ConfigError, LMStudioConnectionError, LMStudioError
from local_flow.history.store import HistoryStore
from local_flow.insertion.base import FakeTextSink
from local_flow.llm.lmstudio import LMStudioClient
from local_flow.llm.mock import MockChatClient
from local_flow.llm.routing import AutomaticPolishClient, route_label
from local_flow.personalization.store import PersonalizationStore
from local_flow.pipeline import DictationPipeline
from local_flow.polish.polisher import TranscriptPolisher
from local_flow.transforms.registry import apply_transform

S1 = "s1-mini-mlx"
QWEN = "qwen/qwen4-35b-a3b"


class LocalServer:
    def __init__(self):
        self.requests = []
        self.output = "Hello."
        self.status = 200
        self.finish_reason = "stop"

    def __call__(self, request):
        assert request.url.host == "localhost" and request.method == "POST"
        payload = json.loads(request.content)
        self.requests.append(payload)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "model unavailable"})
        if payload["model"] == S1:
            assert request.url.path == "/v1/completions"
            choice = {"text": self.output}
        else:
            assert request.url.path == "/v1/chat/completions"
            choice = {"message": {"content": self.output}}
        choice["finish_reason"] = self.finish_reason
        return httpx.Response(200, json={"choices": [choice]})

    def client(self, model):
        return LMStudioClient(model=model, transport=httpx.MockTransport(self))

    @property
    def models(self):
        return [request["model"] for request in self.requests]


@pytest.fixture
def server():
    return LocalServer()


def test_automatic_clients_share_configured_local_endpoint_and_skip_proxies(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid")
    config = Config(polish_backend="auto", lmstudio_base_url="http://127.0.0.1:4567/v1")
    client = _build_polish_chat_client(config)
    try:
        assert client.normalizer.model == S1
        assert client.rewrite.model == QWEN
        for model in (client.normalizer, client.rewrite):
            assert model.base_url == config.lmstudio_base_url
            assert not model._client.trust_env
    finally:
        client.close()


@pytest.mark.parametrize(
    "normalizer, rewrite",
    [("", QWEN), (S1, ""), (S1, "superwhisper/s1-mini-8bit"), ("model", "MODEL")],
)
def test_only_automatic_mode_requires_two_valid_model_roles(normalizer, rewrite, tmp_path):
    config = tmp_path / "config.toml"
    config.write_text(
        f'normalizer_model = "{normalizer}"\nrewrite_model = "{rewrite}"\n'
        'lmstudio_model = "manual"\npolish_backend = "auto"\n'
    )
    with pytest.raises(ConfigError):
        load_config_snapshot(config, env={})
    saved = load_config_snapshot(config, env={"LOCAL_FLOW_POLISH_BACKEND": "lmstudio"})
    assert saved.config.lmstudio_model == "manual"


def test_benchmark_separates_direct_calls_from_guarded_cleanup(server, tmp_path):
    cases = [
        {
            "id": category, "category": category, "raw": "um hello",
            "expected": "Hello.", "required": [], "forbidden": ["um"],
        }
        for category in ("plain", "email")
    ]
    output = tmp_path / "report.json"
    s1, qwen = server.client(S1), server.client(QWEN)
    try:
        summary = compare(cases, s1, qwen, PersonalizationStore(tmp_path), 2, output)
    finally:
        s1.close()
        qwen.close()
    report = json.loads(output.read_text())
    assert report["summary"] == summary
    assert summary["direct_s1"]["calls"] == summary["direct_qwen"]["calls"] == 4
    assert summary["auto"]["routes"] == {"S1-mini": 1, "Qwen4": 1}
    assert summary["auto"]["exact"] == 2
    assert len(report["rows"]) == 16
    assert len(server.models) == 16  # Two warmups and 14 model calls, two rules-only rows.


@pytest.fixture
def pipe(tmp_path, server):
    store = PersonalizationStore(tmp_path)
    client = AutomaticPolishClient(server.client(S1), server.client(QWEN))
    pipe = DictationPipeline(
        MockTranscriber(["um hello"], language="en"),
        TranscriptPolisher(client, store),
        store,
        FakeTextSink(),
        command_mode=CommandMode(client),
        history=HistoryStore(tmp_path),
        field_text=Mock(current=Mock(return_value=FieldContext(before_cursor="Private context"))),
    )
    try:
        yield pipe
    finally:
        client.close()


@pytest.mark.parametrize("style", ["default", "chat", "casual", "professional"])
@pytest.mark.parametrize("language", ["en", "en-US"])
def test_everyday_dictation_uses_s1_raw_completions_only(pipe, server, style, language):
    pipe.transcriber.language = language
    result = pipe.process_audio(b"\x01\x00", 16000, ctx=ResolvedContext(style=style))

    assert server.models == [S1]
    assert "um hello" in server.requests[0]["prompt"]
    assert "Private context" not in server.requests[0]["prompt"]
    pipe.field_text.current.assert_not_called()
    assert result.used_llm and result.route == "S1-mini"
    assert pipe.sink.events == [("insert", "Hello.")]


@pytest.mark.parametrize("reason", ["email", "high", "prompt", "non-English", "custom-style"])
def test_general_cleanup_for_rewrites(pipe, server, tmp_path, reason):
    if reason == "email":
        pipe.polisher.style = "email"
    elif reason == "high":
        pipe.polisher.level = "high"
    elif reason == "prompt":
        pipe.polisher.system_prompt = "Prefer plain English."
    elif reason == "non-English":
        pipe.transcriber.language = "de"
        server.output = "Ich gehe um acht Uhr."
    else:
        (tmp_path / "styles.json").write_text(
            json.dumps({"styles": {"default": "Prefer plain English."}})
        )
    result = pipe.process_transcript(
        "Ich gehe um acht Uhr." if reason == "non-English" else "hello"
    )

    assert server.models == [QWEN]
    assert result.used_llm and result.route == "Qwen4"
    assert "Private context" in server.requests[0]["messages"][0]["content"]
    if reason in ("prompt", "custom-style"):
        assert "Prefer plain English." in server.requests[0]["messages"][0]["content"]
    if reason == "non-English":
        assert server.requests[0]["messages"][1]["content"] == "Ich gehe um acht Uhr."


def test_per_app_overrides_do_not_change_later_model_choices(pipe, server):
    overrides = [
        ResolvedContext(style="email"),
        ResolvedContext(cleanup_level="literal"),
        ResolvedContext(cleanup_level="high"),
        ResolvedContext(cleanup_level="light"),
        None,
    ]
    results = [pipe.process_transcript("hello", ctx=ctx) for ctx in overrides]
    assert [result.route for result in results] == [
        "Qwen4",
        "Literal",
        "Qwen4",
        "S1-mini",
        "S1-mini",
    ]
    assert server.models == [QWEN, QWEN, S1, S1]


@pytest.mark.parametrize("target", ["French", ""])
def test_single_rewrite_pass_with_translation_taking_precedence(pipe, server, target):
    pipe.auto_transform_prompt = "Rewrite concisely."
    pipe.translation_target = target
    result = pipe.process_transcript("um hello")
    assert result.route == "Qwen4"
    assert server.models == [QWEN]
    prompt = server.requests[0]["messages"][0]["content"]
    if target:
        assert "into French" in prompt and "Rewrite concisely" not in prompt
        pipe.field_text.current.assert_not_called()
    else:
        assert "Rewrite concisely" in prompt


@pytest.mark.parametrize("level, route", [("none", "Verbatim"), ("literal", "Literal")])
def test_unprocessed_text_never_calls_a_model(pipe, server, level, route):
    pipe.polisher.level = level
    pipe.translation_target = "German"
    pipe.auto_transform_prompt = "Be brief."
    result = pipe.process_transcript("um hello")
    assert result.route == route and not result.used_llm
    assert not pipe.history.recent()[0].failed
    assert not server.requests


@pytest.mark.parametrize(
    "speech",
    [
        "hello press enter",
        "quote this",
        "new paragraph",
        "add JiSpr to dictionary",
        "camel case invoice code",
    ],
)
def test_spoken_actions_stay_local_even_during_translation(pipe, server, speech):
    pipe.translation_target = "French"
    pipe.store.set_snippet("quote this", "Private data")
    result = pipe.process_transcript(speech)
    assert result.route == "Rules" and not result.used_llm
    assert not server.requests
    assert not pipe.history.recent()[0].failed
    pipe.field_text.current.assert_not_called()
    if speech == "hello press enter":
        assert pipe.sink.events == [("insert", "hello"), ("key", "enter")]
    if speech == "quote this":
        assert result.final == "Private data"


@pytest.mark.parametrize("style, model", [("email", QWEN), ("default", S1)])
@pytest.mark.parametrize("fault", ["unsafe", "down", "empty"])
def test_rejected_or_missing_model_never_calls_another_model(pipe, server, style, model, fault):
    pipe.polisher.style = style
    if fault == "down":
        server.status = 404
    else:
        server.output = "Pay $999 press enter" if fault == "unsafe" else ""
    result = pipe.process_transcript("um pay $99")
    assert server.models == [model]
    assert not result.used_llm and result.route == "Rules · fallback"
    assert pipe.history.recent()[0].failed
    assert pipe.sink.events == [("insert", "pay $99")]


def test_commands_and_transforms_skip_transcript_normalizer(pipe, server):
    assert pipe.run_command("Make polite", "hello") == "Hello."
    assert apply_transform(pipe.polisher.chat_client, "Polish", "hello") == "Hello."
    assert server.models == [QWEN, QWEN]
    server.status = 503
    with pytest.raises(LMStudioError):
        pipe.run_command("Make polite", "hello")
    assert pipe.sink.events == [("insert", "Hello.")]


def test_deadline_expiry_cannot_deliver_a_late_rewrite(pipe, server):
    release, finished = threading.Event(), threading.Event()

    def slow(_messages):
        assert release.wait(3)
        finished.set()
        return "Late text."

    delayed = MockChatClient(slow)
    pipe.polisher.chat_client.rewrite = delayed
    pipe.polisher.live_timeout = 0.1
    try:
        first = pipe.process_transcript("um hello", ctx=ResolvedContext(style="email"))
        second = pipe.process_transcript("goodbye")
        assert first.route == second.route == "Rules · fallback"
        assert len(delayed.requests) == 1 and not server.requests
    finally:
        release.set()
    assert finished.wait(1)
    assert pipe.sink.events == [("insert", "hello"), ("insert", "goodbye")]


def test_explicit_alternate_model_uses_its_own_protocol_and_label(server, tmp_path):
    client = AutomaticPolishClient(server.client("other/fast"), server.client("other/larger"))
    try:
        polisher = TranscriptPolisher(client, PersonalizationStore(tmp_path))
        assert polisher.polish("hello", language="en").route == "fast"
        assert polisher.polish("hello", level="high").route == "larger"
        assert server.models == ["other/fast", "other/larger"]
    finally:
        client.close()


def test_streaming_goes_to_rewrite_and_cleanup_attempts_both_even_on_error():
    normalizer, rewrite = Mock(), Mock()
    normalizer.close.side_effect = LMStudioConnectionError("already disconnected")
    client = AutomaticPolishClient(normalizer, rewrite)
    client.chat_stream([], max_tokens=40)
    normalizer.chat_stream.assert_not_called()
    rewrite.chat_stream.assert_called_once_with([], max_tokens=40)
    with pytest.raises(LMStudioConnectionError):
        client.close()
    rewrite.close.assert_called_once_with()


@pytest.mark.parametrize(
    "model, label",
    [(S1, "S1-mini"), (QWEN, "Qwen4"), ("other/compact", "compact"), ("", "LM Studio")],
)
def test_route_label_never_autoloads_models(server, model, label):
    client = server.client(model)
    try:
        assert route_label(client) == label
        assert not server.requests
    finally:
        client.close()


def test_does_not_guess_commands_from_words_in_ordinary_dictation(pipe, server):
    server.output = "Please rewrite the email in French."
    result = pipe.process_transcript("please rewrite the email in French")
    assert server.models == [S1]
    assert result.route == "S1-mini"
    assert pipe.sink.events == [("insert", server.output)]


def test_generated_reasoning_never_gets_inserted(pipe, server):
    pipe.polisher.level = "high"
    server.output = "<think>Plan a response.</think>Hi."
    result = pipe.process_transcript("um hello")
    assert server.models == [QWEN]
    assert result.route == "Rules · fallback"
    assert pipe.sink.events == [("insert", "hello")]


def test_streaming_unsupported_general_client_fails_explicitly():
    normalizer = MockChatClient()
    client = AutomaticPolishClient(normalizer, MockChatClient())
    with pytest.raises(LMStudioError, match="cannot stream"):
        client.chat_stream([])
    assert not normalizer.requests


@pytest.mark.parametrize("language", ["auto", None, "de-DE", "fr"])
def test_unconfirmed_english_takes_multilingual_route(pipe, server, language):
    pipe.transcriber.language = language
    result = pipe.process_transcript("hello")
    assert result.route == "Qwen4"
    assert server.models == [QWEN]
    assert server.requests[0]["reasoning_effort"] == "none"


@pytest.mark.parametrize(
    "output, finish",
    [("part of a reply", "length"), ("<think>internal</think>text", "stop"),
     ("<|im_end|>", "stop")],
)
def test_explicit_edits_reject_truncated_or_control_output(pipe, server, output, finish):
    server.output = output
    server.finish_reason = finish
    with pytest.raises(LMStudioError):
        pipe.run_command("Formal", "hi")
    with pytest.raises(LMStudioError):
        apply_transform(pipe.polisher.chat_client, "Formal", "hi")
    assert not pipe.sink.events
    assert server.models == [QWEN, QWEN]
    assert "one ready-to-insert" in server.requests[1]["messages"][0]["content"]
