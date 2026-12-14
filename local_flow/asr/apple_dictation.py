"""Optional local macOS 26+ DictationTranscriber backend in the native app."""

from __future__ import annotations

import json
import os
import subprocess
import wave
from collections.abc import Callable, Sequence
from pathlib import Path

from local_flow.asr.base import Transcriber
from local_flow.errors import ASRBackendMissingError, ASRModelMissingError, ConfigError


class AppleDictationTranscriber(Transcriber):
    def __init__(self, language: str, *, helper: Path | None = None) -> None:
        self.language = language
        self._helper = helper or Path(os.environ.get("JISPR_APPLE_SPEECH_HELPER", ""))
        if not self._helper.is_file():
            raise ASRBackendMissingError(
                "Apple Dictation requires the native JiSpr app on macOS 26 or later."
            )
        self._terms: Callable[[], Sequence[str]] = lambda: ()

    @property
    def language(self) -> str:
        return self._language

    @language.setter
    def language(self, value: str) -> None:
        if not value or value == "auto":
            raise ConfigError("Choose an installed language for Apple Dictation.")
        self._language = value

    def set_vocabulary_provider(self, provider: Callable[[], Sequence[str]]) -> None:
        self._terms = provider

    def transcribe(self, pcm: bytes, sample_rate: int) -> str:
        if len(pcm) < 2:
            return ""
        header = json.dumps(
            {
                "language": self.language,
                "sampleRate": sample_rate,
                "hints": [term[:100] for term in self._terms()[:100]],
            }
        ).encode()
        try:
            run = subprocess.run(
                [str(self._helper)],
                input=header + b"\n" + pcm[: len(pcm) // 2 * 2],
                capture_output=True,
                timeout=max(15, len(pcm) / (2 * sample_rate) + 5),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ASRBackendMissingError(
                "Apple Dictation did not respond. Try another local speech engine."
            ) from exc
        if run.returncode == 2:
            raise ASRBackendMissingError("Apple Dictation requires macOS 26 or later.")
        if run.returncode == 4:
            raise ASRModelMissingError(
                "This Dictation language is unavailable on this Mac.",
                hint="Install it in System Settings → Keyboard → Dictation or switch engines.",
            )
        if run.returncode:
            raise ASRModelMissingError("Apple Dictation could not recognize this recording.")
        return run.stdout.decode("utf-8").strip()

    def transcribe_path(self, path: Path) -> str:
        try:
            with wave.open(str(path)) as wav:
                if wav.getsampwidth() == 2 and wav.getnchannels() == 1:
                    return self.transcribe(wav.readframes(wav.getnframes()), wav.getframerate())
        except (wave.Error, EOFError, OSError):
            pass
        raise ASRModelMissingError("Apple Dictation file input requires a mono 16-bit WAV.")
