"""Explicit in-memory practice recordings for comparing verified local models."""

from __future__ import annotations

import statistics
import threading
import time
from collections.abc import Callable
from dataclasses import replace

from local_flow.audio.gain import peak_amplitude
from local_flow.config import Config
from local_flow.errors import ConfigError, LocalFlowError
from local_flow.personalization.store import PersonalizationStore
from local_flow.settings.setup import DownloadManager


def _source(config: Config):
    from local_flow.app import parse_mic_priority
    from local_flow.audio.capture import SounddeviceSource

    return SounddeviceSource(sample_rate=16000, preferred=parse_mic_priority(config.mic_priority))


def _model(config: Config):
    from local_flow.app import _build_transcriber

    return _build_transcriber(config)


class VoiceComparison:
    """One recorder or one inference worker at a time. Never uses history or a sink."""

    def __init__(self, emit: Callable[[dict], None], source=_source, model=_model):
        self.emit = emit
        self.source = source
        self.model = model
        self._samples: list[bytes] = []
        self._cancel = threading.Event()
        self._worker: threading.Thread | None = None
        self._recording: threading.Thread | None = None
        self._stop = threading.Event()
        self._capture: list[bytes | Exception] = []

    @property
    def busy(self) -> bool:
        return self._recording is not None or bool(self._worker and self._worker.is_alive())

    @property
    def active(self) -> bool:
        return self.busy or bool(self._samples)

    def start(self, config: Config) -> None:
        if self.busy or len(self._samples) >= 3:
            raise ConfigError("Finish the current comparison or reset the three samples.")
        mic = self.source(config)
        self._capture.clear()
        self._stop = threading.Event()

        def record() -> None:
            timer = threading.Timer(15, self._stop.set)
            timer.start()
            try:
                self._capture.append(mic.record_until(self._stop, 30)[: 16000 * 2 * 15])
            except Exception as exc:
                self._capture.append(exc)
            finally:
                timer.cancel()

        self._recording = threading.Thread(target=record, name="jispr-sample", daemon=True)
        self._recording.start()

    def _finish(self) -> None:
        if self._recording is not None:
            self._stop.set()
            self._recording.join(timeout=2)
            if self._recording.is_alive():
                raise ConfigError("Waiting for the microphone to stop. Try again.")
            self._recording = None

    def stop(self) -> int:
        if self._recording is None:
            raise ConfigError("Start a practice recording first.")
        self._finish()
        result = self._capture.pop()
        if isinstance(result, Exception):
            raise ConfigError(
                "Recording failed. Check microphone access and try again."
            ) from result
        if len(result) < 6400 or peak_amplitude(result) < 100:
            raise ConfigError("No speech captured. Try a longer phrase.")
        self._samples.append(result)
        return len(self._samples)

    def reset(self, on_ready: Callable[[], None] | None = None) -> None:
        self._cancel.set()
        self._samples.clear()
        self._finish()
        self._capture.clear()
        # An in-flight native decode cannot be interrupted. Acknowledge reset
        # only after the device is free so resuming dictation cannot race it.
        if on_ready is None:
            return
        worker = self._worker
        if worker is None or not worker.is_alive():
            on_ready()
            return

        def wait_until_free() -> None:
            worker.join()
            on_ready()

        threading.Thread(target=wait_until_free, name="jispr-reset", daemon=True).start()

    def run(
        self, config: Config, manager: DownloadManager, ids: object, language: str, job_id: str
    ) -> None:
        if self.busy or not self._samples:
            raise ConfigError("Finish recording a practice phrase before comparing.")
        if (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= 8
            or not all(isinstance(key, str) for key in ids)
            or len(set(ids)) != len(ids)
        ):
            raise ConfigError("Select distinct installed models.")
        catalog = {model["id"]: model for model in manager.inventory()}
        choices = {}
        for key in ids:
            if key not in catalog or language not in catalog[key]["languages"]:
                raise ConfigError("Each model must support the selected language.")
            backend, path = manager.local_model(key)
            choices[key] = replace(
                config,
                asr_backend=backend,
                asr_profile="custom",
                asr_model=str(path),
                asr_language=language,
                asr_device="cpu",
                asr_compute_type="int8",
            )
        self._cancel = cancel = threading.Event()
        samples = tuple(self._samples)
        terms = PersonalizationStore(config.data_dir).dictionary_terms()

        def compare() -> None:
            results = []
            for key, choice in choices.items():
                if cancel.is_set():
                    return
                engine = None
                row = {"model_id": key, "transcripts": [], "median_ms": 0.0, "error": ""}
                try:
                    engine = self.model(choice)
                    engine.set_vocabulary_provider(lambda: terms)
                    engine.prepare()
                    times = []
                    for pcm in samples:
                        if cancel.is_set():
                            return
                        start = time.perf_counter()
                        text = engine.transcribe(pcm, 16000)
                        times.append((time.perf_counter() - start) * 1000)
                        row["transcripts"].append(text)
                    row["median_ms"] = round(statistics.median(times), 2)
                except LocalFlowError as exc:
                    row["error"] = exc.message
                except Exception:
                    row["error"] = "Could not run this installed model."
                finally:
                    if engine is not None and hasattr(engine, "close"):
                        try:
                            engine.close()
                        except Exception:
                            row["error"] = row["error"] or "Could not release this speech model."
                    engine = None
                if cancel.is_set():
                    return
                results.append(row)
                self.emit(
                    {
                        "job_id": job_id,
                        "results": list(results),
                        "done": len(results) == len(choices),
                    }
                )

        self._worker = threading.Thread(target=compare, name="jispr-compare", daemon=True)
        self._worker.start()
