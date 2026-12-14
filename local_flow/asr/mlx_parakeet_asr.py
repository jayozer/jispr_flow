"""Apple-Silicon Parakeet v3 adapter using the public ``parakeet-mlx`` API."""

from __future__ import annotations

import os
import shutil
import tempfile
import wave
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from local_flow.asr.base import Transcriber
from local_flow.errors import ASRBackendMissingError, ASRModelMissingError

DEFAULT_PARAKEET_MODEL = "mlx-community/parakeet-tdt-0.6b-v3"


class MlxParakeetTranscriber(Transcriber):
    """Load multilingual Parakeet directly in JiSpr, without LM Studio.

    Native-rate live PCM uses the library's log-mel frontend directly.
    The path-based decoder is reserved for files and incompatible formats.
    Parakeet detects the spoken language automatically.
    """

    def __init__(
        self,
        model: str = DEFAULT_PARAKEET_MODEL,
        language: str | None = "auto",
        *,
        boost_vocabulary: bool = False,
    ) -> None:
        self._boost = boost_vocabulary
        self._terms: Callable[[], Sequence[str]] = lambda: ()
        self._prepared = False
        try:
            from parakeet_mlx import from_pretrained
        except ImportError as exc:
            raise ASRBackendMissingError(
                "The 'parakeet-mlx' package is not installed.",
                hint="Install the optional backend with `uv sync --extra parakeet-asr`.",
            ) from exc

        self.model_name = model or DEFAULT_PARAKEET_MODEL
        self._language = language
        # MLX streams belong to the thread that creates them. JiSpr's live
        # pipeline builds adapters on its main thread but runs ASR on a
        # persistent processing worker. Keep model construction and every
        # inference on this one owned thread so file, live, recovery, and
        # preview callers can safely invoke the adapter from any thread.
        self._executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="jispr-parakeet"
        )
        try:
            self._model = self._executor.submit(
                from_pretrained, self.model_name
            ).result()
        except Exception as exc:
            self._executor.shutdown(wait=True, cancel_futures=True)
            raise ASRModelMissingError(
                f"Parakeet could not load model {self.model_name!r}: {exc}",
                hint="Use mlx-community/parakeet-tdt-0.6b-v3 or a compatible local "
                "Parakeet MLX model; first use needs network access.",
            ) from exc

    @property
    def language(self) -> str | None:
        return self._language

    @language.setter
    def language(self, value: str | None) -> None:
        # Parakeet v3 detects its supported languages. Keep the configured
        # value so tray/controller code can retain one adapter interface.
        self._language = value

    def prepare(self) -> None:
        # ``from_pretrained`` eagerly loads the weights in __init__, so the
        # benchmark's constructor timer already captures model load time.
        return None

    def set_vocabulary_provider(self, provider: Callable[[], Sequence[str]]) -> None:
        self._terms = provider

    def _vocabulary(self) -> tuple[str, ...]:
        # Read the app-specific context on the caller's thread. Never attach
        # a previous app's booster to a long-lived model.
        if not self._boost:
            return ()
        terms: dict[str, None] = {}
        for term in self._terms():
            word = " ".join(term.lower().split())
            if word and len(word) <= 100:
                terms[word] = None
                if len(terms) == 64:
                    break
        return tuple(terms)

    def _decode_options(self, terms: tuple[str, ...]) -> dict:
        if not terms:
            return {}
        try:
            from parakeet_mlx import Beam, DecodingConfig, boost

            words = boost.words(dict.fromkeys(terms, 2.0), boundary=True)
            booster = boost.lift(boost.prebind(str.lower, words), self._model.vocabulary)
            return {"decoding_config": DecodingConfig(decoding=Beam(beam_size=2, booster=booster))}
        except (ImportError, AttributeError, TypeError, ValueError):
            # Earlier adapters and unusual vocabularies can still use greedy ASR.
            return {}

    def _decode_pcm(self, pcm: bytes, terms: tuple[str, ...]) -> str:
        import mlx.core as mx
        import numpy as np
        from parakeet_mlx.audio import get_logmel

        audio = mx.array(np.frombuffer(pcm, np.int16)).astype(mx.float32) / 32768.0
        mel = get_logmel(audio, self._model.preprocessor_config)
        options = self._decode_options(terms)
        try:
            results = self._model.generate(mel, **options)
        except Exception:
            if not options:
                raise
            results = self._model.generate(mel)
        return str(results[0].text).strip() if results else ""

    def prepare_live(self) -> None:
        if self._prepared or not callable(getattr(self._model, "generate", None)):
            return
        self._executor.submit(self._decode_pcm, bytes(6400), ()).result()
        self._prepared = True

    def close(self) -> None:
        self._executor.shutdown(wait=True, cancel_futures=True)

    def _transcribe_path(self, path: Path) -> str:
        if shutil.which("ffmpeg") is None:
            raise ASRBackendMissingError(
                "Parakeet file transcription and resampling require FFmpeg.",
                hint="Install FFmpeg (for example `brew install ffmpeg`) and retry.",
            )
        terms = self._vocabulary()

        def decode_file():
            return self._model.transcribe(str(path), **self._decode_options(terms))

        try:
            result = self._executor.submit(decode_file).result()
        except Exception as exc:
            raise ASRModelMissingError(
                f"Parakeet could not transcribe with model {self.model_name!r}: {exc}",
                hint="Check that the audio is readable, FFmpeg is installed, and the "
                "Parakeet model cache is complete.",
            ) from exc
        return str(getattr(result, "text", "")).strip()

    def transcribe_path(self, path: Path) -> str:
        return self._transcribe_path(Path(path))

    def transcribe(self, pcm: bytes, sample_rate: int) -> str:
        even_pcm = pcm[: len(pcm) // 2 * 2]
        if not even_pcm:
            return ""
        config = getattr(self._model, "preprocessor_config", None)
        if getattr(config, "sample_rate", None) == sample_rate and callable(
            getattr(self._model, "generate", None)
        ):
            if len(even_pcm) // 2 < getattr(config, "hop_length", 1):
                return ""
            try:
                return self._executor.submit(
                    self._decode_pcm, even_pcm, self._vocabulary()
                ).result()
            except Exception as exc:
                raise ASRModelMissingError(
                    "Parakeet could not transcribe this recording.",
                    hint="Verify the installed model or switch local speech engines.",
                ) from exc
        temp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        temp_path = Path(temp.name)
        temp.close()
        try:
            with wave.open(str(temp_path), "wb") as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)
                wav_file.setframerate(sample_rate)
                wav_file.writeframes(even_pcm)
            return self._transcribe_path(temp_path)
        finally:
            try:
                os.unlink(temp_path)
            except FileNotFoundError:
                pass
