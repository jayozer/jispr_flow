"""Check local model edits before interpreting any generated text as commands."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from local_flow.polish.rules import (
    apply_dictation_commands,
    enforce_dictionary_detailed,
    extract_dictionary_additions,
    snippet_matches,
)

_DAY = re.compile(r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b", re.I)
_NEGATION = re.compile(r"(?:\b(?:never|no|not|cannot)|n['’]t)\b", re.I)
_TECHNICAL = re.compile(r"[/\\@_]|[\w.]\.\w|^\.\w|[a-z][A-Z]")
_FORMATTING = re.compile(
    r"\b(?:new\s*line|new\s+paragraph|(?:press|hit)\s+(?:tab|enter)|"
    r"camel case|snake case|all caps)\b", re.I,
)


def _literals(text: str) -> list[str]:
    """Match whole surface forms, including signs, decimals and filenames."""
    result = []
    for part in text.split():
        token = part.strip("()[]{}<>«»”“\"'\x60").rstrip(".,;:!?")
        if re.search(r"\d", token) or _TECHNICAL.search(token):
            result.append(token)
    return result


def _controls(text: str, snippets: Mapping[str, str]) -> tuple:
    return (
        apply_dictation_commands(text)[1],
        [m.casefold().split() for m in _FORMATTING.findall(text)],
        [term.casefold() for term in extract_dictionary_additions(text)[1]],
        [trigger for _, _, trigger in snippet_matches(text, snippets)],
    )


def changed_content(
    source: str,
    candidate: str,
    terms: Sequence[str],
    snippets: Mapping[str, str],
    *,
    translating: bool = False,
) -> str | None:
    """Reject changed commands and damaged literals, allowing new punctuation."""
    if _controls(source, snippets) != _controls(candidate, snippets):
        return "changed a spoken command or snippet"
    if not translating and _DAY.findall(source.lower()) != _DAY.findall(candidate.lower()):
        return "changed a weekday"
    if not translating and len(_NEGATION.findall(source)) != len(_NEGATION.findall(candidate)):
        return "changed a negation"
    # Compare canonical forms so "postgresql" → "PostgreSQL" is allowed.
    source, before = enforce_dictionary_detailed(source, terms)
    candidate, after = enforce_dictionary_detailed(candidate, terms)
    if any(after.get(term, 0) < count for term, count in before.items()):
        return "changed a dictionary term"
    original = _literals(source)
    # Spelled numbers can legitimately become digits. Once a literal is
    # present, preserve its exact text, order, and multiplicity.
    if original and original != _literals(candidate):
        return "changed a number or technical term"
    return None
