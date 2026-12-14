"""Combine rule-based cleanup with the LM Studio polish pass."""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import TypeVar

from local_flow.context.field_text import FieldContext, FieldTextProvider
from local_flow.errors import LMStudioConnectionError, LMStudioError, LMStudioResponseError
from local_flow.llm.base import ChatClient
from local_flow.llm.routing import RULES_FALLBACK, AutomaticPolishClient, route_label
from local_flow.personalization.store import DEFAULT_STYLES, PersonalizationStore
from local_flow.polish.prompting import build_polish_messages
from local_flow.polish.rules import clean_transcript, remove_fillers
from local_flow.polish.s1_mini import has_protected_speech, split_transcript
from local_flow.polish.safety import changed_content

_T = TypeVar("_T")


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise LMStudioConnectionError("Live writing time limit reached. Using rules.")
    return remaining


_ASSISTANT_PREFIX = re.compile(
    r"^\s*(?:assistant|ai)\s*:|^\s*(?:sure|certainly|of course|here['’]s)\b",
    re.IGNORECASE,
)
_GRATITUDE = re.compile(r"\b(?:thank(?:s| you)?|much appreciated)\b", re.IGNORECASE)
_GRATITUDE_REPLY = re.compile(
    r"\b(?:you(?:['’]re| are) welcome|my pleasure|glad to help|anytime)\b",
    re.IGNORECASE,
)


def _unsafe_polish_reason(source: str, candidate: str) -> str | None:
    """Explain why an LLM completion is not a faithful transcript rewrite.

    The polisher is not a chatbot. Model-template tokens, assistant preambles,
    and conversational replies are strong evidence that the local model
    answered the transcript instead of editing it. The check is deliberately
    narrow: legitimate dictated phrases such as "You're welcome" remain valid
    when they were present in ``source``.
    """
    if any(token in candidate.lower() for token in ("<|", "|>", "<think", "</think")):
        return "response contained model control tokens"
    if _ASSISTANT_PREFIX.search(candidate) and not _ASSISTANT_PREFIX.search(source):
        return "response looked like an assistant reply"
    if (
        _GRATITUDE.search(source)
        and not _GRATITUDE_REPLY.search(source)
        and _GRATITUDE_REPLY.search(candidate)
    ):
        return "response answered the dictated text instead of polishing it"
    return None


@dataclass
class PolishResult:
    rough: str
    cleaned: str
    polished: str
    used_llm: bool = False
    warnings: list[str] = field(default_factory=list)
    route: str = "Rules"


class TranscriptPolisher:
    """Rules first, then an optional LLM pass.

    With ``chat_client=None`` (or when LM Studio is unreachable and
    ``fallback_to_rules`` is on), the rule-cleaned text is returned so
    dictation keeps working offline.
    """

    def __init__(
        self,
        chat_client: ChatClient | None,
        store: PersonalizationStore,
        style: str = "default",
        level: str = "medium",
        fallback_to_rules: bool = True,
        system_prompt: str = "",
        language: str | None = None,
        live_timeout: float = 0.0,
    ) -> None:
        self.chat_client = chat_client
        self.store = store
        self._style = style
        self._level = level
        self.fallback_to_rules = fallback_to_rules
        self.system_prompt = system_prompt
        self.language = language
        self.live_timeout = live_timeout
        self._busy = threading.Lock()

    @property
    def style(self) -> str:
        """Default style name used by :meth:`polish` when called without an
        explicit ``style=`` override.

        Settable so a caller (e.g. the tray app's Style submenu) can change
        the active style for future utterances without rebuilding the
        pipeline.
        """
        return self._style

    @style.setter
    def style(self, value: str) -> None:
        self._style = value

    @property
    def level(self) -> str:
        """Cleanup level used by :meth:`polish` (literal|none|light|medium|high; see
        ``local_flow.config.Config.cleanup_level``).

        Settable so a caller can change the active cleanup level for future
        utterances without rebuilding the pipeline, mirroring ``style`` above.
        """
        return self._level

    @level.setter
    def level(self, value: str) -> None:
        self._level = value

    def deadline(self) -> float | None:
        """One shared budget for all optional writing calls on a live utterance."""
        return time.monotonic() + self.live_timeout if self.live_timeout > 0 else None

    def within_deadline(self, work: Callable[[], _T], deadline: float | None) -> _T:
        """Abandon late output. While a request drains, subsequent calls use rules."""
        if deadline is None:
            return work()
        _remaining(deadline)
        if not self._busy.acquire(blocking=False):
            raise LMStudioConnectionError("Previous writing request still pending. Using rules.")
        future: Future[_T] = Future()

        def run() -> None:
            try:
                try:
                    value = work()
                finally:
                    self._busy.release()
            except BaseException as exc:
                future.set_exception(exc)
            else:
                future.set_result(value)

        try:
            threading.Thread(target=run, name="jispr-polish", daemon=True).start()
        except RuntimeError as exc:
            self._busy.release()
            raise LMStudioConnectionError("Unable to start writing worker.") from exc
        try:
            return future.result(timeout=_remaining(deadline))
        except TimeoutError as exc:
            raise LMStudioConnectionError("Live writing time limit reached. Using rules.") from exc

    def polish(
        self,
        rough: str,
        style: str | None = None,
        field_context: FieldContext | None = None,
        language: str | None = None,
        *,
        level: str | None = None,
        field_provider: FieldTextProvider | None = None,
        protected_terms: tuple[str, ...] = (),
        translation_target: str = "",
        transform_prompt: str = "",
        deadline: float | None = None,
    ) -> PolishResult:
        """Apply rules, then optionally clean up or translate using the local model.

        Per-app style and level overrides only affect this utterance. A lazy
        field provider prevents unnecessary AX reads, including on S1-mini,
        empty input, failed model resolution and rules-only dictations.
        """
        level = level or self.level
        if level in ("none", "literal"):
            route = "Literal" if level == "literal" else "Verbatim"
            return PolishResult(rough=rough, cleaned=rough, polished=rough, route=route)

        language = language if language is not None else self.language
        cleaned = clean_transcript(rough, language=language)
        result = PolishResult(rough=rough, cleaned=cleaned, polished=cleaned)
        if not cleaned:
            return result
        client = self.chat_client
        if client is None:
            if translation_target:
                result.warnings.append("Translation needs a general local model. Using rules.")
            return result

        deadline = self.deadline() if deadline is None else deadline
        snippets = self.store.snippets()
        automatic = isinstance(client, AutomaticPolishClient)
        if automatic and (
            has_protected_speech(rough, snippets)
            or (rough != cleaned and has_protected_speech(cleaned, snippets))
        ):
            if translation_target or transform_prompt:
                result.warnings.append("Using rules to preserve spoken commands and snippets.")
            return result

        requested_style = style if style is not None else self.style
        style_name, style_rules = self.store.style_rules(requested_style)
        missing_style = bool(requested_style and style_name != requested_style)
        custom = bool(
            missing_style
            or style_rules != DEFAULT_STYLES.get(style_name)
            or self.system_prompt.strip()
        )
        if automatic:
            client = client.select(
                language=language,
                style=style_name,
                level=level,
                custom_instructions=bool(custom or translation_target or transform_prompt),
            )

        def rewrite() -> PolishResult:
            # A timed-out worker must never mutate the fallback result.
            candidate = PolishResult(
                rough=rough, cleaned=cleaned, polished=cleaned, route=RULES_FALLBACK
            )
            normalizer = client.is_transcript_normalizer
            if deadline is not None:
                _remaining(deadline)
            if normalizer:
                if translation_target:
                    raise LMStudioResponseError("Translation requires a general local model.")
                if custom:
                    raise LMStudioResponseError(
                        "S1-mini cannot apply custom polish instructions or styles; using rules. "
                        "Select Gemma or another general-purpose model to use those instructions."
                    )
                if not automatic and has_protected_speech(rough, snippets):
                    raise LMStudioResponseError(
                        "Using rules to preserve spoken commands and snippet triggers with S1-mini."
                    )
                candidate = self._normalize(
                    client, candidate, style_name, language, level,
                    snippets=snippets, protected_terms=protected_terms, deadline=deadline,
                )
            else:
                if missing_style:
                    candidate.warnings.append(
                        f"style {requested_style!r} not found; using {style_name!r}"
                    )
                candidate = self._general(
                    client, candidate, style_name, style_rules, level,
                    field_context=field_context,
                    field_provider=field_provider,
                    translation_target=translation_target,
                    transform_prompt=transform_prompt,
                    snippets=snippets,
                    protected_terms=protected_terms,
                    deadline=deadline,
                )
            if candidate.used_llm:
                candidate.route = "S1-mini" if normalizer else route_label(client)
            return candidate

        try:
            return self.within_deadline(rewrite, deadline)
        except LMStudioError as exc:
            if not self.fallback_to_rules:
                raise
            result.warnings.append(f"LM Studio polish skipped: {exc.message}")
            result.route = RULES_FALLBACK
            return result

    def _general(
        self,
        client: ChatClient,
        result: PolishResult,
        style_name: str,
        style_rules: str,
        level: str,
        *,
        field_context: FieldContext | None,
        field_provider: FieldTextProvider | None,
        translation_target: str,
        transform_prompt: str,
        snippets: dict[str, str],
        protected_terms: tuple[str, ...],
        deadline: float | None,
    ) -> PolishResult:
        cleaned = result.cleaned
        terms = self.store.dictionary_terms()
        instructions = self.system_prompt
        if translation_target:
            if has_protected_speech(result.rough, snippets):
                raise LMStudioResponseError(
                    "Translation skipped to preserve spoken commands and snippets."
                )
            instructions += (
                f"\nTranslate the cleaned transcript into {translation_target}. "
                "Return only the translation. Preserve names, numbers and technical terms."
            )
        else:
            if transform_prompt:
                instructions += (
                    "\nApply this final rewrite as part of the same cleanup pass. "
                    f"Return only the transformed text.\n{transform_prompt.strip()}"
                )
            if field_context is None and field_provider is not None:
                field_context = field_provider.current()
        messages = build_polish_messages(
            cleaned,
            dictionary_terms=terms[:64],
            style_name=style_name,
            style_rules=style_rules,
            level=level,
            field_context=field_context,
            additional_system_prompt=instructions,
        )
        if deadline is not None:
            _remaining(deadline)
        polished = client.chat(messages)
        if polished.strip():
            # Application-specific vocabulary is for local verification
            # only. Do not append it to the prompt or global dictionary.
            reason = _unsafe_polish_reason(cleaned, polished) or changed_content(
                cleaned, polished, [*terms, *protected_terms], snippets,
                translating=bool(translation_target),
            )
            if reason is not None:
                result.warnings.append(f"LM Studio polish rejected: {reason}")
                return result
            result.polished = polished
            result.used_llm = True
        elif translation_target:
            result.warnings.append("Translation returned no text. Using rules.")
        elif transform_prompt:
            result.warnings.append("The rewrite returned no text. Using rules.")
        return result

    def _normalize(
        self,
        client: ChatClient,
        result: PolishResult,
        style_name: str,
        language: str | None,
        level: str,
        *,
        snippets: dict[str, str],
        protected_terms: tuple[str, ...],
        deadline: float | None,
    ) -> PolishResult:
        """Keep the specialized model independent of general-purpose prompts.

        Feed raw ASR text so rule-based backtracking cannot discard the context
        needed to resolve a self-correction. Rules remain the failure fallback.
        Field context and arbitrary instructions are never put in S1's prompt.
        """
        rough = result.rough
        if language and language.lower().split("-")[0] not in ("en", "english", "auto"):
            raise LMStudioResponseError("S1-mini supports English only; using rules.")
        if level == "high":
            result.warnings.append(
                "S1-mini applies standard cleanup; high-level rewriting is unused."
            )
        chunks = split_transcript(rough)
        if style_name == "email" and len(chunks) > 1:
            raise LMStudioResponseError("S1-mini email is too long for one pass; using rules.")
        outputs: list[str] = []
        terms = [*self.store.dictionary_terms(), *protected_terms]
        for chunk in chunks:
            if deadline is not None:
                _remaining(deadline)
            candidate = client.normalize_transcript(chunk, style=style_name)
            # Empty is valid for filler/noise, never proof that a meaningful
            # utterance should be discarded (including an accidental blank response).
            if not candidate.strip() and re.search(r"\w", remove_fillers(chunk)):
                raise LMStudioResponseError("S1-mini returned no text for speech; using rules.")
            reason = _unsafe_polish_reason(chunk, candidate) or changed_content(
                clean_transcript(chunk), candidate, terms, snippets
            )
            if reason or has_protected_speech(candidate, snippets):
                reason = reason or "introduced a spoken command or snippet"
                raise LMStudioResponseError(
                    f"S1-mini cleanup rejected: {reason}."
                )
            if candidate:
                outputs.append(candidate)
        polished = "\n\n".join(outputs)
        if has_protected_speech(polished, snippets):
            raise LMStudioResponseError("S1-mini introduced a command across chunks; using rules.")
        result.polished = polished
        result.used_llm = True
        return result
