"""Headless push-to-talk previews, adaptive hands-free pauses, and PCM peaks."""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable
from unittest.mock import Mock

import pytest

from local_flow.asr.streaming import CoalescingPreview
from local_flow.audio.gain import peak_amplitude
from local_flow.audio.vad import MockVAD, split_segments


def test_preview_queues_one_decode_and_snapshots_latest_window_on_worker():
    pending: list[Callable[[], None]] = []
    shown: list[str] = []
    asr = Mock()
    asr.transcribe.return_value = " draft "
    stream = CoalescingPreview(
        asr, 1000, shown.append, submit=pending.append, interval_ms=100, window_s=0.2
    )
    stream.feed(b"a" * 199)
    assert not pending
    stream.feed(b"a")
    for _ in range(10):
        stream.feed(b"b" * 200)
    assert len(pending) == 1
    asr.transcribe.assert_not_called()
    pending.pop()()
    asr.transcribe.assert_called_once_with(b"b" * 400, 1000)
    assert shown == ["draft"]
    stream.feed(b"c" * 199)
    assert not pending


def test_preview_close_suppresses_inflight_and_queued_results():
    pending: list[Callable[[], None]] = []
    shown: list[str] = []
    started, release = threading.Event(), threading.Event()

    def slow_decode(pcm, rate):
        started.set()
        release.wait(timeout=2)
        return "late draft"

    asr = Mock()
    asr.transcribe.side_effect = slow_decode
    stream = CoalescingPreview(asr, 1000, shown.append, submit=pending.append)
    stream.feed(b"a" * 1200)
    worker = threading.Thread(target=pending.pop())
    worker.start()
    try:
        assert started.wait(timeout=1)
        stream.feed(b"b" * 1200)
        stream.close()
        stream.close()
        stream.feed(b"c" * 1200)
    finally:
        release.set()
        worker.join(timeout=2)
    assert not worker.is_alive()
    assert len(pending) == 1
    pending.pop()()
    assert not shown
    asr.transcribe.assert_called_once()


def test_preview_retries_after_failure_and_skips_blank():
    shown: list[str] = []
    asr = Mock()
    asr.transcribe.side_effect = [RuntimeError("preview failed"), " ", "next"]
    stream = CoalescingPreview(asr, 1000, shown.append, submit=lambda fn: fn())
    for _ in range(3):
        stream.feed(b"x" * 1200)
    assert shown == ["next"]


def _lengths(decisions: list[bool], **options) -> list[int]:
    frame = b"\0\0" * 480
    segments = split_segments(frame * len(decisions), 16000, MockVAD(decisions), **options)
    return [len(pcm) // len(frame) for pcm in segments]


def test_adaptive_shortens_fluent_utterances_and_respects_explicit_shorter_cap():
    speech = [True] * 5 + [False] * 24
    assert _lengths(speech) == [5 + 20]
    assert _lengths(speech, adaptive=True) == [5 + 12]
    assert _lengths(speech, adaptive=True, silence_ms=300) == [5 + 10]


@pytest.mark.parametrize(("gap", "wait"), [(2, 12), (8, 16), (11, 20)])
def test_adaptive_uses_longest_recent_hesitation_then_resets(gap, wait):
    phrase = [True] * 4
    end = [False] * 25
    decisions = phrase + [False] * gap + phrase + [False] + phrase + end + phrase + end
    assert _lengths(decisions, adaptive=True) == [3 * len(phrase) + gap + 1 + wait, 4 + 12]


@pytest.mark.parametrize("accelerated", [False, True])
def test_peak_ignores_partial_sample_and_handles_full_negative_scale(monkeypatch, accelerated):
    if accelerated:
        pytest.importorskip("numpy")
    else:
        monkeypatch.setitem(sys.modules, "numpy", None)
    assert peak_amplitude(b"\x00\x80\xff\x7f\xff") == 32768
    assert peak_amplitude(b"\xff\x7f\x01") == 32767
    assert peak_amplitude(b"\x00\x00\xff") == 0
