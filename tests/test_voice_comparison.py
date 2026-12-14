"""Exercise the comparison worker and native JSON protocol with in-memory audio."""

import io
import json
import threading
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from local_flow.app_host import AppHost
from local_flow.errors import ConfigError
from local_flow.personalization.store import PersonalizationStore
from local_flow.settings import comparison
from local_flow.settings.controller import SettingsController
from local_flow.settings.service import SettingsService

_PCM = b"\x00\x10" * 4000
_WAIT = 3


class _Output(io.StringIO):
    """Signal the reset reply even when it arrives on another thread."""

    def __init__(self):
        super().__init__()
        self.reset_reply = threading.Event()

    def write(self, line):
        count = super().write(line)
        message = json.loads(line)
        if message.get("id") == "reset" and message["event"] == "reply":
            self.reset_reply.set()
        return count

    def events(self, name):
        messages = (json.loads(line) for line in self.getvalue().splitlines())
        return [message for message in messages if message["event"] == name]


class _Bridge:
    def __init__(self, tmp_path):
        self.output = _Output()
        self.session = Mock(running=True)
        self.session.stop.return_value = True
        self.manager = Mock()
        self.manager.inventory.return_value = [
            {"id": "fast", "languages": ["en"], "verified": True},
            {"id": "multi", "languages": ["fr", "en"], "verified": True},
        ]
        self.files = {
            "fast": ("faster-whisper", tmp_path / "fast"),
            "multi": ("mlx-whisper", tmp_path / "multi"),
        }
        self.manager.local_model.side_effect = self.files.__getitem__
        service = SettingsService(
            env={"LOCAL_FLOW_DATA_DIR": str(tmp_path), "LOCAL_FLOW_ASR_PROFILE": "fast"},
            default_path=tmp_path / "config.toml",
        )
        self.host = AppHost(
            input_stream=io.StringIO(),
            output_stream=self.output,
            controller=SettingsController(service=service),
            session_factory=lambda *_: self.session,
            model_manager_factory=lambda *_args, **_kwargs: self.manager,
        )
        self.comparison = self.host.comparison
        self.mic = Mock()
        self.mic.record_until.return_value = _PCM
        self.comparison.source = Mock(return_value=self.mic)
        self.engine = Mock()
        self.engine.transcribe.return_value = "Example"
        self.comparison.model = Mock(return_value=self.engine)
        self.release = threading.Event()

    def send(self, command, *, request_id=None, **payload):
        self.host.handle(
            {
                "v": 1,
                "id": request_id or command,
                "command": command,
                "payload": payload,
            }
        )

    def record(self):
        self.send("compare_start")
        self.send("compare_stop")
        return self.output.events("reply")[-1]["result"]["count"]

    def run(self, *ids, language="en", job="current"):
        self.send("compare_run", model_ids=list(ids), language=language, job_id=job)

    def finish(self):
        worker = self.comparison._worker
        worker.join(timeout=_WAIT)
        assert not worker.is_alive()
        return [event["comparison"] for event in self.output.events("comparison")]


@pytest.fixture
def bridge(tmp_path):
    bridge = _Bridge(tmp_path)
    try:
        yield bridge
    finally:
        bridge.release.set()
        bridge.comparison.reset()
        if bridge.comparison._worker is not None:
            bridge.finish()
        bridge.host.setup.close()


def test_host_releases_normal_session_before_capture_and_requires_explicit_restart(bridge):
    bridge.send("start")

    def source(config):
        bridge.session.stop.assert_called_once()
        bridge.session.close.assert_called_once()
        assert bridge.host.session is None
        return bridge.mic

    bridge.comparison.source.side_effect = source
    assert bridge.record() == 1
    assert bridge.output.events("runtime")[-1]["running"] is False
    assert bridge.comparison.active and not bridge.comparison.busy
    for command in ("start", "reload", "setup_apply"):
        with pytest.raises(ConfigError):
            bridge.send(command)
    bridge.send("compare_reset", request_id="reset")
    assert bridge.output.reset_reply.is_set()
    assert not bridge.comparison.active
    bridge.session.start.assert_called_once()
    bridge.send("start")
    assert bridge.session.start.call_count == 2


@pytest.mark.parametrize("state", ["recording", "preview", "processing", "idle"])
def test_host_never_opens_microphone_while_live_runtime_is_busy_or_cannot_stop(bridge, state):
    bridge.send("start")
    bridge.host.state = state
    bridge.session.stop.return_value = False
    with pytest.raises(ConfigError):
        bridge.send("compare_start")
    assert bridge.host.session is bridge.session
    assert bridge.session.stop.call_count == int(state == "idle")
    bridge.session.close.assert_not_called()
    bridge.comparison.source.assert_not_called()


def test_three_identical_captures_reach_each_verified_model_with_timed_results(
    bridge, monkeypatch, tmp_path
):
    PersonalizationStore(tmp_path).add_dictionary_term("JiSpr")
    files_before = set(tmp_path.rglob("*"))
    audio = [_PCM, _PCM * 2, _PCM * 61]
    bridge.mic.record_until.side_effect = audio
    assert [bridge.record() for _ in audio] == [1, 2, 3]
    with pytest.raises(ConfigError):
        bridge.send("compare_start")
    fast, multi = Mock(), Mock()
    fast.transcribe.side_effect = ["One", "Two", "Three"]
    multi.transcribe.side_effect = ["1", "2", "3"]
    bridge.comparison.model.side_effect = [fast, multi]
    ticks = iter([0, 0.010, 1, 1.100, 2, 2.050, 3, 3.025, 4, 4.040, 5, 5.080])
    monkeypatch.setattr(comparison, "time", SimpleNamespace(perf_counter=lambda: next(ticks)))
    bridge.run("fast", "multi")
    first, final = bridge.finish()
    assert first["job_id"] == final["job_id"] == "current"
    assert first["done"] is False and final["done"] is True
    assert first["results"] == final["results"][:1]
    assert final["results"] == [
        {"model_id": "fast", "transcripts": ["One", "Two", "Three"], "median_ms": 50, "error": ""},
        {"model_id": "multi", "transcripts": ["1", "2", "3"], "median_ms": 40, "error": ""},
    ]
    assert bridge.manager.local_model.call_args_list == [call("fast"), call("multi")]
    for model_id, engine, invocation in zip(
        ("fast", "multi"), (fast, multi), bridge.comparison.model.call_args_list, strict=True
    ):
        (config,) = invocation.args
        backend, path = bridge.files[model_id]
        assert (config.asr_backend, config.asr_model) == (backend, str(path))
        assert config.asr_language == "en" and config.asr_profile == "custom"
        assert engine.set_vocabulary_provider.call_args.args[0]() == ["JiSpr"]
        engine.prepare.assert_called_once()
        assert engine.transcribe.call_args_list == [
            call(sample[: 15 * 16000 * 2], 16000) for sample in audio
        ]
        engine.close.assert_called_once()
    bridge.manager.start.assert_not_called()
    assert set(tmp_path.rglob("*")) == files_before
    assert bridge.host.controller.service.load().config.asr_profile == "fast"


@pytest.mark.parametrize("failure", [OSError("device failed"), b"", _PCM[:6300], bytes(8000)])
def test_capture_failure_does_not_reserve_a_sample_slot(bridge, failure):
    bridge.mic.record_until.side_effect = [failure, _PCM]
    with pytest.raises(ConfigError):
        bridge.record()
    assert not bridge.comparison.active
    assert bridge.record() == 1


def test_reset_discards_unfinished_capture_and_never_runs_without_a_sample(bridge):
    with pytest.raises(ConfigError):
        bridge.send("compare_stop")
    bridge.send("compare_start")
    assert bridge.comparison.busy
    with pytest.raises(ConfigError):
        bridge.send("compare_start")
    with pytest.raises(ConfigError):
        bridge.run("fast")
    bridge.send("compare_reset", request_id="reset")
    assert bridge.output.reset_reply.is_set()
    assert not bridge.comparison.active
    with pytest.raises(ConfigError):
        bridge.run("fast")
    bridge.comparison.model.assert_not_called()


@pytest.mark.parametrize(
    ("ids", "language"),
    [
        (None, "en"),
        ("fast", "en"),
        ([], "en"),
        ([123], "en"),
        (["fast", "fast"], "en"),
        ([str(i) for i in range(9)], "en"),
        (["unknown"], "en"),
        (["multi", "fast"], "fr"),
        (["multi"], "de"),
    ],
)
def test_invalid_selection_rejects_the_whole_job_before_loading_any_model(bridge, ids, language):
    bridge.record()
    with pytest.raises(ConfigError):
        bridge.send("compare_run", model_ids=ids, language=language, job_id="invalid")
    bridge.comparison.model.assert_not_called()
    assert not bridge.output.events("comparison")
    assert bridge.comparison.active and not bridge.comparison.busy


def test_comparison_rechecks_verification_even_if_inventory_says_installed(bridge):
    bridge.record()
    bridge.manager.local_model.side_effect = [bridge.files["fast"], ConfigError("Verify first")]
    with pytest.raises(ConfigError, match="Verify first"):
        bridge.run("fast", "multi")
    bridge.manager.start.assert_not_called()
    bridge.comparison.model.assert_not_called()
    assert not bridge.output.events("comparison")


@pytest.mark.parametrize(
    ("phase", "error", "visible"),
    [
        ("prepare", ConfigError("Unavailable model"), "Unavailable model"),
        ("transcribe", RuntimeError("raw backend details"), "Could not run this installed model."),
        ("close", OSError("cleanup failed"), "Could not release this speech model."),
    ],
)
def test_model_failure_closes_engine_and_reports_other_model(bridge, phase, error, visible):
    bridge.record()
    broken = Mock()
    broken.transcribe.return_value = "First"
    getattr(broken, phase).side_effect = error
    bridge.comparison.model.side_effect = [broken, bridge.engine]
    bridge.run("fast", "multi")
    _, final = bridge.finish()
    assert final["done"]
    failed, success = final["results"]
    assert failed["error"] == visible
    assert success["transcripts"] == ["Example"]
    assert success["error"] == ""
    broken.close.assert_called_once()
    bridge.engine.close.assert_called_once()


def test_reset_waits_for_inference_to_exit_without_emitting_stale_results(bridge):
    entered = threading.Event()

    def slow(pcm, rate):
        entered.set()
        if not bridge.release.wait(_WAIT):
            raise RuntimeError("Test did not unblock recognition")
        return "stale"

    bridge.engine.transcribe.side_effect = slow
    bridge.record()
    bridge.run("fast", "multi", job="old")
    assert entered.wait(_WAIT)
    bridge.send("compare_reset", request_id="reset")
    assert not bridge.output.reset_reply.is_set()
    assert bridge.comparison.busy
    for command in ("compare_start", "start"):
        with pytest.raises(ConfigError):
            bridge.send(command)
    bridge.release.set()
    assert bridge.output.reset_reply.wait(_WAIT)
    assert not bridge.comparison.active
    bridge.engine.close.assert_called_once()
    bridge.comparison.model.assert_called_once()
    assert not bridge.output.events("comparison")
    assert len([reply for reply in bridge.output.events("reply") if reply["id"] == "reset"]) == 1
    bridge.engine.transcribe.side_effect = None
    assert bridge.record() == 1
    bridge.run("multi", language="fr", job="new")
    (final,) = bridge.finish()
    assert final["job_id"] == "new" and final["done"]
    assert final["results"][0]["transcripts"] == ["Example"]
