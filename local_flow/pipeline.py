"""Dictation pipeline: audio -> VAD -> ASR -> rules -> LLM polish -> insertion."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from local_flow.asr.base import Transcriber
from local_flow.audio.gain import normalize_peak
from local_flow.audio.vad import VoiceActivityDetector, split_segments
from local_flow.commands.command_mode import CommandMode
from local_flow.context.field_text import FieldTextProvider
from local_flow.context.frontmost import FrontmostAppProvider
from local_flow.context.router import ContextRouter, ResolvedContext
from local_flow.errors import ConfigError, LMStudioError
from local_flow.history.store import HistoryStore
from local_flow.insertion.base import TextSink
from local_flow.llm.routing import RULES_FALLBACK, AutomaticPolishClient
from local_flow.personalization.corrections import CorrectionStore
from local_flow.personalization.store import PersonalizationStore
from local_flow.polish.polisher import TranscriptPolisher
from local_flow.polish.rules import (
    apply_dictation_commands,
    apply_spoken_code_syntax,
    enforce_dictionary,
    enforce_dictionary_detailed,
    expand_snippets,
    extract_dictionary_additions,
    snippet_matches,
)

_WHISPER_MAX_GAIN = 24.0


@dataclass
class DictationResult:
    rough: str
    cleaned: str
    polished: str
    final: str
    actions: list[str] = field(default_factory=list)
    used_llm: bool = False
    warnings: list[str] = field(default_factory=list)
    inserted: bool = False
    duration_s: float = 0.0
    app_id: str = ""
    app_name: str = ""
    corrections_applied: int = 0
    delivery: str = "inserted"
    route: str = "Rules"


def _stage(callback: Callable[[str], None] | None, name: str) -> None:
    """An optional timing observer must never cause a duplicate delivery."""
    if callback is not None:
        try:
            callback(name)
        except Exception:
            pass


class DictationPipeline:
    def __init__(
        self,
        transcriber: Transcriber,
        polisher: TranscriptPolisher,
        store: PersonalizationStore,
        sink: TextSink,
        command_mode: CommandMode | None = None,
        history: HistoryStore | None = None,
        router: ContextRouter | None = None,
        auto_transform_prompt: str | None = None,
        field_text: FieldTextProvider | None = None,
        corrections: CorrectionStore | None = None,
        frontmost: FrontmostAppProvider | None = None,
        on_dictation: Callable[[DictationResult], None] | None = None,
        translation_target: str = "",
        snippet_variables: Callable[[str], str] | None = None,
    ) -> None:
        self.transcriber = transcriber
        self.polisher = polisher
        self.store = store
        self.sink = sink
        self.command_mode = command_mode
        self.history = history
        self.router = router
        self.auto_transform_prompt = auto_transform_prompt
        self.field_text = field_text
        self.last_transcript: str = ""
        self.corrections = corrections
        self.frontmost = frontmost
        self.on_dictation = on_dictation
        self.translation_target = translation_target
        self.snippet_variables = snippet_variables

    def process_audio(
        self,
        pcm: bytes,
        sample_rate: int,
        vad: VoiceActivityDetector | None = None,
        frame_ms: int = 30,
        silence_ms: int = 600,
        sink_override: TextSink | None = None,
        normalize_segments: bool = False,
        *,
        can_insert: Callable[[], bool] | None = None,
        on_stage: Callable[[str], None] | None = None,
        ctx: ResolvedContext | None = None,
    ) -> DictationResult:
        """Transcribe a PCM buffer (VAD-segmented when a VAD is given).

        Raw PCM is always segmented before optional whisper-mode gain. This
        ordering is important: normalizing first turns harmless ambient noise
        into full-scale input and causes Whisper's common empty-audio
        hallucinations. Only segments that the raw-audio VAD accepted are
        boosted, with a finite gain cap.
        """
        if vad is not None:
            segments = split_segments(
                pcm, sample_rate, vad, frame_ms=frame_ms, silence_ms=silence_ms
            )
        else:
            segments = [pcm] if pcm else []
        if normalize_segments:
            segments = [normalize_peak(segment, max_gain=_WHISPER_MAX_GAIN) for segment in segments]
        texts = [self.transcriber.transcribe(seg, sample_rate) for seg in segments]
        _stage(on_stage, "recognition")
        literal = self.polisher.level == "literal" or (ctx and ctx.cleanup_level == "literal")
        rough = " ".join(texts) if literal else " ".join(t.strip() for t in texts if t.strip())
        duration_s = sum(len(seg) for seg in segments) / (2 * sample_rate) if sample_rate else 0.0
        result = self.process_transcript(
            rough,
            duration_s=duration_s,
            sink_override=sink_override,
            can_insert=can_insert,
            on_stage=on_stage,
            ctx=ctx,
        )
        if pcm and not rough:
            result.warnings.append("no speech detected; nothing inserted")
        return result

    def process_transcript(
        self,
        rough: str,
        duration_s: float = 0.0,
        sink_override: TextSink | None = None,
        *,
        can_insert: Callable[[], bool] | None = None,
        on_stage: Callable[[str], None] | None = None,
        ctx: ResolvedContext | None = None,
    ) -> DictationResult:
        """Run the text half of the pipeline and insert the result.

        ``sink_override``, when given, wins outright over BOTH the router's
        per-app sink override (``ctx.sink``, see ``ContextRouter``) and this
        pipeline's own configured ``self.sink`` -- this is what lets the
        scratchpad dictate-to-pad hotkey (see ``local_flow.app._run_loop``)
        force every insertion into the active note regardless of which app is
        frontmost. ``ctx`` (style, app_id for history) is still resolved and
        applied normally either way -- only the SINK portion of routing is
        overridden. ``None`` (the default) is byte-identical to before this
        parameter existed.

        ``sink_override`` also disables ``self.field_text`` for this call:
        the focused field's existing text describes wherever the CURSOR
        happens to be, not wherever this utterance is actually landing (the
        scratchpad note), so consulting it would steer polish off a field
        the text never touches.
        """
        supplied_context = ctx is not None
        if ctx is None:
            ctx = self.router.resolve() if self.router is not None else ResolvedContext()
        level = ctx.cleanup_level or self.polisher.level
        if self.polisher.level == "literal":
            level = "literal"
        cleanup = level not in ("none", "literal")
        vocabulary = ctx.vocabulary if sink_override is None else ()
        deadline = self.polisher.deadline()
        # Automatic mode folds the final rewrite into one general-model request.
        # Manual mode retains its existing separate post-personalization transform.
        automatic = isinstance(self.polisher.chat_client, AutomaticPolishClient)
        polish = self.polisher.polish(
            rough,
            style=ctx.style,
            level=level,
            field_provider=self.field_text if sink_override is None else None,
            language=getattr(self.transcriber, "language", None),
            protected_terms=vocabulary,
            translation_target=self.translation_target,
            transform_prompt=(self.auto_transform_prompt or "") if automatic else "",
            deadline=deadline,
        )
        result = DictationResult(
            rough=rough,
            cleaned=polish.cleaned,
            polished=polish.polished,
            final=polish.polished,
            used_llm=polish.used_llm,
            route=polish.route,
            warnings=list(polish.warnings),
            duration_s=duration_s,
            app_id=ctx.app_id if sink_override is None else "",
            app_name=ctx.app_name if sink_override is None else "",
        )

        # A supplied context belongs to the original destination. Never
        # switch its corrections to an unrelated app during a slow rewrite.
        if not supplied_context and sink_override is None and self.frontmost is not None:
            if self.on_dictation is not None or (
                self.corrections is not None and self.corrections.path.is_file()
            ):
                try:
                    origin = self.frontmost.current()
                    result.app_id, result.app_name = origin.app_id, origin.title
                except Exception:
                    result.app_id, result.app_name = "", ""

        dict_counts: dict[str, int] = {}
        replacements = 0
        private = False
        if level != "literal":
            dict_counts, replacements, private = self._personalize(
                result, vocabulary, cleanup, deadline
            )

        _stage(on_stage, "polish")
        sink = sink_override if sink_override is not None else (ctx.sink or self.sink)
        self._deliver(result, sink, can_insert, review=sink_override is None, private=private)
        _stage(on_stage, "insertion")

        if dict_counts:
            self.store.record_term_uses(dict_counts)

        if rough and self.history is not None and not private:
            self.history.append_new(
                rough=rough,
                final=result.final,
                used_llm=result.used_llm,
                app=ctx.app_id,
                duration_s=duration_s,
                replacements=replacements,
                failed=not result.used_llm and polish.route == RULES_FALLBACK,
            )
        return result

    def _personalize(
        self,
        result: DictationResult,
        vocabulary: tuple[str, ...],
        cleanup: bool,
        deadline: float | None,
    ) -> tuple[dict[str, int], int, bool]:
        """Parse spoken actions before inserting any literal user data."""
        text, counts = enforce_dictionary_detailed(result.polished, self.store.dictionary_terms())
        text, _ = enforce_dictionary(text, vocabulary)
        text, actions = apply_dictation_commands(text)
        if actions and actions != apply_dictation_commands(result.rough)[1]:
            result.warnings.append("Skipped a key command missing from the original dictation.")
        else:
            result.actions = actions

        replacements = sum(counts.values())
        if cleanup:
            text, code_count = apply_spoken_code_syntax(text)
            replacements += code_count
        text, additions = extract_dictionary_additions(text)
        for term in additions:
            if self.store.add_dictionary_term(term):
                result.warnings.append(f"added '{term}' to dictionary")
            else:
                result.warnings.append(f"'{term}' already in dictionary")

        # Only a spoken trigger may read the clipboard. Do this after all
        # command parsing and never pass an expansion to either model call.
        snippets = self.store.snippets()
        matches = snippet_matches(text, snippets)
        if matches:
            spoken = snippet_matches(result.rough, snippets)
            triggers = [key for _, _, key in matches]
            if triggers == [key for _, _, key in spoken]:
                text, count = expand_snippets(text, snippets, self.snippet_variables)
                replacements += count
                private = any("{clipboard}" in snippets[key] for key in triggers)
                if private:
                    result.final = text
                    return counts, replacements, True
            else:
                result.warnings.append("Skipped a snippet missing from the original dictation.")

        if text and cleanup:
            if not matches:
                text = self._transform(text, result, deadline)
            # Learned replacements must remain literal, even if they
            # contain command phrases or snippet triggers.
            if self.corrections is not None:
                try:
                    text, result.corrections_applied = self.corrections.apply(
                        text, app_id=result.app_id
                    )
                    replacements += result.corrections_applied
                except (ConfigError, OSError) as exc:
                    result.warnings.append(f"learned corrections unavailable: {exc}")
        result.final = text
        return counts, replacements, False

    def _transform(
        self, text: str, result: DictationResult, deadline: float | None
    ) -> str:
        client = self.polisher.chat_client
        prompt = self.auto_transform_prompt
        if (
            not prompt
            or client is None
            or isinstance(client, AutomaticPolishClient)
            or self.translation_target
            or not result.used_llm
        ):
            return text
        from local_flow.transforms.registry import apply_transform

        try:
            transformed = self.polisher.within_deadline(
                lambda: apply_transform(client, prompt, text), deadline
            )
            if transformed.strip():
                return transformed
            result.warnings.append(
                "auto-transform returned no text; keeping the untransformed text"
            )
        except LMStudioError as exc:
            result.warnings.append(f"auto-transform skipped: {exc.message}")
        return text

    def _deliver(
        self,
        result: DictationResult,
        sink: TextSink,
        can_insert: Callable[[], bool] | None,
        *,
        review: bool,
        private: bool,
    ) -> None:
        def allowed() -> bool:
            try:
                return can_insert is None or can_insert()
            except Exception:
                return False

        if result.final:
            if not allowed():
                result.delivery = "held"
            else:
                sink.insert(result.final)
                if (
                    sink.name == "clipboard-only"
                    or getattr(sink, "last_used", None) == "clipboard-only"
                ):
                    result.delivery = "copied"
                else:
                    result.inserted = True
                    # An implicit follow-up command must never send the
                    # clipboard to the writing model as its fallback target.
                    self.last_transcript = "" if private else result.final

            # Notify before any more side effects so a failed key or disk
            # write cannot hide the latest recoverable text.
            if self.on_dictation is not None and review:
                try:
                    self.on_dictation(result)
                except Exception:
                    result.warnings.append("Teach Me Once review could not be updated")
        if result.delivery != "inserted":
            return
        for action in result.actions:
            if not allowed() or sink.name == "clipboard-only":
                if not result.inserted:
                    result.delivery = "held"
                result.warnings.append("Skipped a key because the destination was unavailable.")
                break
            sink.press_key(action)
            result.inserted = True

    def run_command(
        self, instruction: str, target_text: str | None = None, *,
        can_insert: Callable[[], bool] | None = None,
    ) -> str:
        """Command mode: transform target (or last transcript) and insert it."""
        if self.command_mode is None:
            raise ValueError("Command mode is not configured for this pipeline.")
        transformed = self.command_mode.run(
            instruction,
            target_text=target_text,
            last_transcript=self.last_transcript,
        )
        transformed, _dict_count = enforce_dictionary(transformed, self.store.dictionary_terms())
        if transformed and (can_insert is None or can_insert()):
            self.sink.insert(transformed)
        return transformed
