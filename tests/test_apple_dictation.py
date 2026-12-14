"""Exercise the Apple helper boundary without Speech.framework or audio devices."""

import json
import subprocess
import wave

import pytest

from local_flow.app import _build_transcriber
from local_flow.asr.apple_dictation import AppleDictationTranscriber
from local_flow.config import Config
from local_flow.errors import ASRBackendMissingError, ASRModelMissingError, ConfigError


def test_apple_helper_receives_only_request_and_even_pcm(monkeypatch, tmp_path):
    helper = tmp_path / "helper"
    helper.touch()
    monkeypatch.setenv("JISPR_APPLE_SPEECH_HELPER", str(helper))
    engine = _build_transcriber(Config(asr_backend="apple-dictation", asr_language="fr-CA"))

    def run(args, *, input, capture_output, timeout):
        header, data = input.split(b"\n", 1)
        assert args == [str(helper)] and capture_output and timeout >= 15
        assert json.loads(header) == {
            "sampleRate": 16000, "language": "fr-CA", "hints": ["Montréal"]
        }
        assert data == b"\x00\x10"
        return subprocess.CompletedProcess(args, 0, "  Montréal\n".encode())

    engine.set_vocabulary_provider(lambda: ["Montréal"])
    monkeypatch.setattr(subprocess, "run", run)
    assert engine.transcribe(b"\x00\x10\x03", 16000) == "Montréal"
    assert engine.transcribe(b"", 16000) == ""
    path = tmp_path / "example.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(b"\x00\x10")
    assert engine.transcribe_path(path) == "Montréal"


@pytest.mark.parametrize("code", [2, 4, 5, "timeout"])
def test_apple_helper_fails_locally(monkeypatch, tmp_path, code):
    helper = tmp_path / "helper"
    helper.touch()

    def fail(args, **kwargs):
        if code == "timeout":
            raise subprocess.TimeoutExpired(args, 15)
        return subprocess.CompletedProcess(args, code, b"", b"private")

    monkeypatch.setattr(subprocess, "run", fail)
    expected = ASRBackendMissingError if code in (2, "timeout") else ASRModelMissingError
    with pytest.raises(expected) as raised:
        AppleDictationTranscriber("en", helper=helper).transcribe(bytes(2000), 16000)
    assert "private" not in str(raised.value)


def test_apple_requires_specific_language_and_helper(tmp_path):
    with pytest.raises(ConfigError):
        AppleDictationTranscriber("auto")
    with pytest.raises(ASRBackendMissingError):
        AppleDictationTranscriber("en", helper=tmp_path / "missing")
