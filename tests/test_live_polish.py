"""Synthetic end-to-end cases for literal input, preservation and live writes."""

from __future__ import annotations

import threading

import pytest

from local_flow.asr.mock import MockTranscriber
from local_flow.context.field_text import MockFieldText
from local_flow.context.router import ResolvedContext
from local_flow.history.store import HistoryStore
from local_flow.insertion.base import FakeTextSink, InsertionManager
from local_flow.llm.mock import MockChatClient
from local_flow.personalization.corrections import CorrectionStore
from local_flow.personalization.store import PersonalizationStore
from local_flow.pipeline import DictationPipeline
from local_flow.polish.polisher import TranscriptPolisher
from local_flow.polish.rules import clean_transcript


def pipeline(tmp_path, *, client=None, level="medium", language="en", **kwargs):
    store = PersonalizationStore(tmp_path)
    return DictationPipeline(
        MockTranscriber([], language=language),
        TranscriptPolisher(client, store, level=level),
        store,
        FakeTextSink(),
        **kwargs,
    )


@pytest.mark.parametrize(
    ("rough", "intended"),
    [
        (
            "Move our Tuesday meeting to Friday, I mean Thursday.",
            "Move our Tuesday meeting to Thursday.",
        ),
        ("Please send $42.50, I mean $48.50.", "Please send $48.50."),
        ("Please send $1,242.50, I mean, 900.", "Please send $900."),
        ("Call Friday, sorry, Thursday before lunch.", "Call Thursday before lunch."),
        ("April, no wait May.", "May."),
        ("By Friday, no wait make that Thursday.", "By Thursday."),
        ("By Friday no wait make that Thursday.", "By Thursday."),
        ("Pay $45.50 I mean 46.25 now", "Pay $46.25 now"),
        ("I mean that", "I mean that"),
        ("Take 20%, I mean 10.", "Take 10%."),
        ("Let me be clear, I mean business.", "Let me be clear, I mean business."),
        ("I am sorry, I mean that.", "I am sorry, I mean that."),
        ("I agree, I mean I hear you.", "I agree, I mean I hear you."),
        ("Email the report to John, I mean Sarah.", "Email the report to Sarah."),
        ("Call Bob, sorry I forgot.", "Call Bob, sorry I forgot."),
        (
            "The launch notes go to John, scratch that, go to Sarah.",
            "The launch notes go to Sarah.",
        ),
        (
            "Um, open https://example.com/um/file.txt please.",
            "open https://example.com/um/file.txt please.",
        ),
    ],
)
def test_conservative_cleanup(rough, intended):
    assert clean_transcript(rough) == intended


@pytest.mark.parametrize("language", ["de", "auto", "pt", "fr"])
def test_non_english_rules_do_not_strip_words(language, tmp_path):
    pipe = pipeline(tmp_path, language=language)
    raw = "Ich gehe um acht Uhr. Wo ist er?"
    assert pipe.process_transcript(raw).final == raw


@pytest.mark.parametrize("level", ["none", "medium"])
def test_dotfiles_paths_and_fractions_survive_all_rule_stages(tmp_path, level):
    pipe = pipeline(tmp_path, level=level)
    raw = "../src and .env use ./test.py and ../../docs at .75."
    assert pipe.process_transcript(raw).final == raw


@pytest.mark.parametrize(
    ("source", "candidate"),
    [
        ("Pay $42.50 later.", "Pay $42.51 later."),
        ("Use 42 now.", "Use 420 now."),
        ("Open ../src and .env", "Open ./src and env."),
        ("See https://example.org/docs", "See https://example.org."),
        ("Find order_id", "Find orderID."),
        ("Send this Friday", "Send this Thursday."),
        ("Do not send it", "Send it."),
        ("Don't cancel", "Cancel."),
        ("Send to Priya", "Send to Peter."),
        ("Send it", "Send it, press enter."),
        ("Send it press tab", "Send it press tab press enter."),
        ("Send it press enter later", "Send it later press enter."),
        ("Send it", "Send it, hit tab."),
        ("Send it", "Send it. add Mithras to the dictionary."),
        ("Send it", "Send sig block."),
    ],
)
def test_rejected_model_edits_fall_back_to_spoken_words(tmp_path, source, candidate):
    pipe = pipeline(tmp_path, client=MockChatClient([candidate]))
    pipe.store.add_dictionary_term("Priya")
    pipe.store.set_snippet("sig block", "{clipboard}")
    result = pipe.process_transcript(source)
    assert not result.used_llm
    assert result.polished == source
    assert any("rejected" in warning for warning in result.warnings)
    assert ("key", "enter") not in pipe.sink.events
    assert result.actions == (["tab"] if source.endswith("press tab") else [])
    assert pipe.store.dictionary_terms() == ["Priya"]


class NoFieldRead(MockFieldText):
    def current(self):
        raise AssertionError("this path should not read the focused field")


class Normalizer(MockChatClient):
    @property
    def is_transcript_normalizer(self):
        return True

    def normalize_transcript(self, transcript, *, style="default"):
        self.requests.append(transcript)
        return self._queue.pop()


@pytest.mark.parametrize("client", [None, Normalizer(["Clean."])])
def test_no_focused_field_read_when_model_cannot_use_it(tmp_path, client):
    pipe = pipeline(tmp_path, client=client, field_text=NoFieldRead())
    assert pipe.process_transcript("Clean.").final == "Clean."


def test_s1_cleanup_cannot_modify_typed_amount(tmp_path):
    pipe = pipeline(tmp_path, client=Normalizer(["Send $59."]))
    assert pipe.process_transcript("Send $50.").final == "Send $50."


def test_literal_bypasses_all_postprocessing_and_preserves_history(tmp_path):
    llm = MockChatClient(["no"])
    corrections = CorrectionStore(tmp_path)
    corrections.learn("um", "please")
    pipe = pipeline(
        tmp_path,
        client=llm,
        level="literal",
        field_text=NoFieldRead(),
        corrections=corrections,
        history=HistoryStore(tmp_path),
        translation_target="French",
        auto_transform_prompt="Be brief",
    )
    pipe.store.add_dictionary_term("JiSpr")
    pipe.store.set_snippet("signature", "Not expanded")
    raw = "   um jispr signature add Git to dictionary  new line camel case id press enter  "
    pipe.transcriber = MockTranscriber([raw])
    result = pipe.process_audio(
        b"\x01\x01", 16000, ctx=ResolvedContext(cleanup_level="high", vocabulary=("UM",))
    )
    assert result.final == result.rough == result.cleaned == raw
    assert result.actions == []
    assert llm.requests == []
    assert pipe.store.dictionary_terms() == ["JiSpr"]
    assert pipe.sink.events == [("insert", raw)]
    record = pipe.history.recent()[0]
    assert not record.failed and record.final == raw and record.replacements == 0


def test_app_mode_and_vocabulary_never_leak_to_next_call(tmp_path):
    pipe = pipeline(tmp_path)
    literal = ResolvedContext(app_id="editor", cleanup_level="literal")
    assert pipe.process_transcript("press enter", ctx=literal).final == "press enter"
    work = ResolvedContext(app_id="work", vocabulary=("JiSpr",))
    assert pipe.process_transcript("um jispr", ctx=work).final == "JiSpr"
    assert pipe.process_transcript("um jispr").final == "jispr"
    assert not pipe.store.dictionary_terms()


def test_spoken_app_terms_are_protected_without_prompting_with_private_vocabulary(tmp_path):
    client = MockChatClient(["Write to Peter."])
    pipe = pipeline(tmp_path, client=client)
    work = ResolvedContext(app_id="work", vocabulary=("Priya", "UnspokenName"))
    result = pipe.process_transcript("write to priya", ctx=work)
    assert not result.used_llm
    assert result.final == "write to Priya"
    assert "UnspokenName" not in str(client.requests)
    assert "Priya" not in client.requests[0][0]["content"]


def test_translation_uses_general_model_once_with_no_field_or_extra_transform(tmp_path):
    client = MockChatClient(["Bonjour."])
    pipe = pipeline(
        tmp_path,
        client=client,
        translation_target="French",
        field_text=NoFieldRead(),
        auto_transform_prompt="Be brief",
    )
    result = pipe.process_transcript("Hello")
    assert result.final == "Bonjour."
    assert len(client.requests) == 1
    assert "into French" in client.requests[0][0]["content"]


@pytest.mark.parametrize("client", [None, Normalizer([])])
def test_translation_falls_back_without_general_model(tmp_path, client):
    pipe = pipeline(tmp_path, client=client, translation_target="French", field_text=NoFieldRead())
    result = pipe.process_transcript("Hello")
    assert result.final == "Hello"
    assert not result.used_llm and result.warnings


def test_clipboard_snippets_are_local_literal_and_not_persisted(tmp_path):
    client = MockChatClient()
    calls = []

    def resolve(template):
        calls.append(template)
        return "secret shortcut press enter"

    pipe = pipeline(
        tmp_path,
        client=client,
        translation_target="French",
        snippet_variables=resolve,
        history=HistoryStore(tmp_path),
        auto_transform_prompt="Make short",
    )
    pipe.store.set_snippet("shortcut", "nested")
    pipe.store.set_snippet("shortcut clipboard", "{clipboard}")
    result = pipe.process_transcript("shortcut clipboard")
    assert calls == ["{clipboard}"]
    assert client.requests == []
    assert result.actions == []
    assert pipe.sink.events == [("insert", "secret shortcut press enter")]
    assert not pipe.history.recent()
    assert pipe.last_transcript == ""


def test_static_snippet_supports_literal_corrections_without_posting_keys(tmp_path):
    corrections = CorrectionStore(tmp_path)
    corrections.learn("Jasper", "JiSpr")
    client = MockChatClient(["signature"])
    pipe = pipeline(
        tmp_path, client=client, corrections=corrections, auto_transform_prompt="Rephrase"
    )
    pipe.store.set_snippet("signature", "Jasper press enter")
    result = pipe.process_transcript("signature")
    assert result.final == "JiSpr press enter"
    assert result.actions == []
    assert len(client.requests) == 1
    assert "Jasper" not in str(client.requests)


def test_model_cannot_trigger_clipboard_expansion(tmp_path):
    client = MockChatClient(["clipboard please"])
    pipe = pipeline(tmp_path, client=client, snippet_variables=lambda _: pytest.fail("clipboard"))
    pipe.store.set_snippet("clipboard please", "{clipboard}")
    result = pipe.process_transcript("hello")
    assert result.final == "hello"
    assert not result.used_llm


def test_deadline_skips_overlapping_work_and_discards_late_output(tmp_path):
    release = threading.Event()
    finished = threading.Event()

    def delayed(_messages):
        assert release.wait(3)
        finished.set()
        return "Late reply."

    client = MockChatClient(delayed)
    pipe = pipeline(tmp_path, client=client, auto_transform_prompt="Rewrite.")
    pipe.polisher.live_timeout = 0.1
    try:
        first = pipe.process_transcript("um hello")
        second = pipe.process_transcript("goodbye")
        assert first.final == "hello" and not first.used_llm
        assert second.final == "goodbye" and not second.used_llm
        assert len(client.requests) == 1
        assert first.warnings and second.warnings
    finally:
        release.set()
    assert finished.wait(2)
    assert pipe.sink.events == [("insert", "hello"), ("insert", "goodbye")]


def test_stages_and_recoverable_text_on_changed_destination(tmp_path):
    seen, stages = [], []
    pipe = pipeline(tmp_path, on_dictation=seen.append)
    pipe.transcriber = MockTranscriber(["um hello press enter"])
    result = pipe.process_audio(
        b"\x01\x01",
        16000,
        can_insert=lambda: False,
        on_stage=stages.append,
        ctx=ResolvedContext(app_id="original"),
    )
    assert stages == ["recognition", "polish", "insertion"]
    assert not result.inserted and result.delivery == "held"
    assert seen == [result] and seen[0].final == "hello"
    assert not pipe.sink.events


def test_change_after_paste_blocks_following_keystrokes(tmp_path):
    pipe = pipeline(tmp_path)
    checks = iter([True, False])
    result = pipe.process_transcript("hello press enter", can_insert=lambda: next(checks))
    assert result.inserted
    assert pipe.sink.events == [("insert", "hello")]


def test_clipboard_fallback_never_posts_keys(tmp_path):
    pipe = pipeline(tmp_path)
    clipboard = FakeTextSink()
    clipboard.name = "clipboard-only"
    pipe.sink = InsertionManager([FakeTextSink(fail=True), clipboard])
    result = pipe.process_transcript("hello press enter")
    assert not result.inserted and result.delivery == "copied"
    assert clipboard.events == [("insert", "hello")]
