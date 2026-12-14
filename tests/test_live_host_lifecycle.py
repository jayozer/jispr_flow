"""Run the native app host's real queues with synthetic input and no desktop APIs."""

import io
import json
import queue
import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest

from local_flow import app, app_host, live
from local_flow.asr.mock import MockTranscriber
from local_flow.config import Config
from local_flow.context.frontmost import AppInfo, MockFrontmostApp
from local_flow.context.profiles import AppProfile, AppProfiles
from local_flow.insertion.base import FakeTextSink
from local_flow.insertion.recall import Focus
from local_flow.personalization.corrections import CorrectionStore
from local_flow.personalization.store import PersonalizationStore

_TIMEOUT = 5
_EDITOR = AppInfo("org.example.editor", "Editor")
_CHAT = AppInfo("org.example.chat", "Chat")
_RAW = "um send atlas to jispr press enter"


class _Speech(MockTranscriber):
    """Pause recognition after the processor has received a real recording."""

    def __init__(self):
        super().__init__([_RAW], language="en")
        self.entered = threading.Event()
        self.release = threading.Event()
        self.vocabularies = []
        self.warmups = []

    def set_vocabulary_provider(self, provider):
        self.vocabulary = provider

    def prepare_live(self):
        self.warmups.append(threading.current_thread())

    def transcribe(self, pcm, sample_rate):
        self.entered.set()
        if not self.release.wait(_TIMEOUT):
            raise RuntimeError("Test did not release recognition")
        self.vocabularies.append(self.vocabulary())
        return super().transcribe(pcm, sample_rate)


class _Microphone:
    def record_until(self, stop, frame_ms):
        return b"\x00\x20" * 480 if stop.wait(_TIMEOUT) else b""


class _Keyboard:
    def __init__(self, ready):
        self.ready = ready
        self.stopped = threading.Event()

    def run(self, on_press, on_release, on_cancel):
        self.press, self.release = on_press, on_release
        self.ready.put(self)
        if not self.stopped.wait(_TIMEOUT):
            raise RuntimeError("Test did not stop the listener")

    def dictate(self):
        self.press()
        self.release()

    def stop(self):
        self.stopped.set()


class _Runtime:
    def __init__(self, tmp_path, monkeypatch):
        config = Config(
            data_dir=tmp_path,
            hotkey="f9",
            audio_recovery=False,
            history_enabled=False,
            polish_backend="rules",
            context_awareness=False,
            context_styles=True,
        )
        self.frontmost = MockFrontmostApp(_EDITOR)
        self.focus = Focus("field", (4, 0))
        self.sink = FakeTextSink()
        self.speech = _Speech()
        self.ready = queue.Queue()
        self.idle = threading.Event()
        self.results = []
        self.stream = io.StringIO()
        self.reporter = app_host.JSONLReporter(
            app_host.JSONLWriter(self.stream),
            state_callback=lambda state: self.idle.set() if state == "idle" else None,
            dictation_callback=self.results.append,
        )
        monkeypatch.setattr(app, "_build_transcriber", lambda config: self.speech)
        monkeypatch.setattr(app, "_build_sink", lambda config: self.sink)
        monkeypatch.setattr(live, "focused_field", lambda: self.focus)
        monkeypatch.setattr(
            "local_flow.context.frontmost.create_frontmost_provider", lambda: self.frontmost
        )
        monkeypatch.setattr(
            "local_flow.audio.capture.SounddeviceSource", lambda **kw: _Microphone()
        )
        monkeypatch.setattr("local_flow.hotkeys.base.create_mouse_listener", lambda cfg: None)
        monkeypatch.setattr(
            "local_flow.hotkeys.base.create_hotkey_listener",
            lambda cfg, **kw: _Keyboard(self.ready),
        )
        self.session = app_host.RuntimeSession(config, self.reporter)

    def start(self):
        self.idle.clear()
        self.session.start()
        return self.ready.get(timeout=_TIMEOUT)

    def events(self):
        return [json.loads(line) for line in self.stream.getvalue().splitlines()]

    def states(self):
        return [event["state"] for event in self.events() if event["event"] == "state"]


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    runtime = _Runtime(tmp_path, monkeypatch)
    try:
        yield runtime
    finally:
        runtime.speech.release.set()
        assert runtime.session.stop()
        runtime.session.close()


def test_stop_during_recognition_blocks_text_and_keys_and_drains_before_restart(
    runtime, monkeypatch
):
    runtime.start().dictate()
    assert runtime.speech.entered.wait(_TIMEOUT)
    # Simulate a native host stop timeout. Keep the processor blocked
    # until the caller has received an honest "still stopping" response.
    with monkeypatch.context() as patch:
        patch.setattr(app_host, "_JOIN_TIMEOUT", 0.02)
        assert not runtime.session.stop()
    assert runtime.session.running
    runtime.speech.release.set()
    assert runtime.session.stop()
    assert not runtime.sink.events
    assert "held" in runtime.states() and "inserted" not in runtime.states()
    assert runtime.results[0].delivery == "held"

    runtime.start().dictate()
    assert runtime.idle.wait(_TIMEOUT)
    assert runtime.session.stop()
    assert runtime.sink.events == [("insert", "send atlas to jispr"), ("key", "enter")]


def test_stop_discards_mouse_enter_waiting_behind_slow_recognition(runtime, monkeypatch):
    # Only stopping the auxiliary listener releases recognition. This
    # guarantees that the queued Enter reaches the worker after Stop.
    mouse = SimpleNamespace(
        run=lambda *_: runtime.speech.release.wait(_TIMEOUT),
        stop=runtime.speech.release.set,
    )
    monkeypatch.setattr("local_flow.hotkeys.base.create_mouse_listener", lambda cfg: mouse)
    runtime.session.config = replace(runtime.session.config, mouse_enter_button="middle")
    runtime.start().dictate()
    assert runtime.speech.entered.wait(_TIMEOUT)
    mouse.on_enter()
    assert runtime.session.stop()
    assert runtime.results[0].delivery == "held"
    assert runtime.sink.events == []


def test_repeated_start_stop_leaves_no_idle_callback_workers(runtime):
    existing = set(threading.enumerate())
    for cycle in range(20):
        keyboard = runtime.start()
        assert runtime.session.stop()
        assert not runtime.session.running
        assert keyboard.stopped.is_set()
        assert len(runtime.speech.warmups) == cycle + 1
        assert not any(worker.is_alive() for worker in runtime.speech.warmups)
        assert not [
            thread
            for thread in set(threading.enumerate()) - existing
            if thread.name in {"jispr-engine", "jispr-callback", "jispr-polish"}
        ]
        # A late native key callback from this cycle must be a no-op.
        keyboard.dictate()
    assert not runtime.speech.calls
    assert not runtime.sink.events


def test_listener_exiting_on_its_own_retires_the_stop_watcher_before_restart(runtime):
    # A native hook can return early, e.g. when permission is revoked.
    # Restart without calling stop(), which would mask an abandoned watcher.
    for _ in range(3):
        existing = set(threading.enumerate())
        keyboard = runtime.start()
        workers = set(threading.enumerate()) - existing
        keyboard.stopped.set()
        for worker in workers:
            worker.join(timeout=1)
        assert not runtime.session.running
        assert not [worker.name for worker in workers if worker.is_alive()]


@pytest.mark.parametrize(
    "changed", [Focus("other", (4, 0)), Focus("field", (5, 0)), Focus(secure=True)]
)
def test_focus_change_during_asr_holds_recoverable_text_and_sends_no_keys(runtime, changed):
    runtime.start().dictate()
    assert runtime.speech.entered.wait(_TIMEOUT)
    runtime.focus = changed
    runtime.speech.release.set()
    assert runtime.idle.wait(_TIMEOUT)
    assert runtime.session.stop()
    assert runtime.sink.events == []
    assert "held" in runtime.states()
    (result,) = runtime.results
    assert result.delivery == "held" and not result.inserted
    # Recall is in memory. Never exercise an OS clipboard or AX operation.
    assert runtime.reporter.recall._last == (result.final, _RAW, Focus())


def test_original_app_vocabulary_survives_focus_switch_and_resets_on_next_capture(
    runtime, tmp_path
):
    PersonalizationStore(tmp_path).add_dictionary_term("JiSpr")
    AppProfiles(tmp_path).update(_EDITOR.app_id, AppProfile(_EDITOR.app_id, vocabulary=("Atlas",)))
    CorrectionStore(tmp_path).learn("new topic", "NewTopic", app_id=_EDITOR.app_id)
    keyboard = runtime.start()
    keyboard.dictate()
    assert runtime.speech.entered.wait(_TIMEOUT)
    runtime.frontmost.info = _CHAT
    runtime.speech.release.set()
    assert runtime.idle.wait(_TIMEOUT)
    (first,) = runtime.results
    assert (first.app_id, first.delivery, first.final) == (
        _EDITOR.app_id,
        "held",
        "send Atlas to JiSpr",
    )
    assert not runtime.sink.events

    runtime.idle.clear()
    keyboard.dictate()
    assert runtime.idle.wait(_TIMEOUT)
    assert runtime.session.stop()
    assert runtime.speech.vocabularies == [["Atlas", "NewTopic", "JiSpr"], ["JiSpr"]]
    assert runtime.results[-1].app_id == _CHAT.app_id
    assert runtime.sink.events == [("insert", "send atlas to JiSpr"), ("key", "enter")]


def test_jsonl_timing_counts_queue_and_separate_stages_without_content(runtime, monkeypatch):
    # Release, processing notification, processor start, ASR, polish, insertion.
    ticks = iter([5.0, 5.01, 5.02, 5.07, 5.10, 5.4])
    clock = SimpleNamespace(monotonic=lambda: next(ticks))
    monkeypatch.setattr(app, "time", clock)
    monkeypatch.setattr(live, "time", clock)
    runtime.speech.release.set()
    runtime.start().dictate()
    assert runtime.idle.wait(_TIMEOUT)
    assert runtime.session.stop()
    events = runtime.events()
    (processing,) = [event for event in events if event.get("state") == "processing"]
    assert processing["release_elapsed_ms"] == pytest.approx(10)
    (timing,) = [event for event in events if event["event"] == "timing"]
    assert timing["timing"] == {
        "queue_ms": 20,
        "recognition_ms": 50,
        "polish_ms": 30,
        "insertion_ms": 300,
        "total_ms": 400,
        "route": "Rules",
    }
    assert runtime.states()[:4] == ["recording", "processing", "inserted", "idle"]
