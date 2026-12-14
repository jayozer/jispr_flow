"""Deterministic, testable text rules applied around the LLM polish step.

These rules run locally with no model involved:

- filler removal ("um", "uh", ...)
- backtracking ("send it to John, scratch that, send it to Sarah")
- dictionary enforcement (canonical spellings such as "PostgreSQL")
- snippet expansion (spoken trigger phrases -> stored text)
- dictation commands ("new line", "new paragraph", trailing "press enter")
- spoken dictionary additions ("add JiSpr to the dictionary")
- spoken code syntax ("camel case order total" -> "orderTotal")
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from functools import lru_cache

FILLER_WORDS: frozenset[str] = frozenset(
    {"um", "umm", "uh", "uhh", "uhm", "er", "erm", "ah", "hmm", "mhm"}
)

# Explicit deletions remove the last clause. Conversational corrections
# normally replace just one value, e.g. "send $42, I mean $48".
BACKTRACK_MARKERS: tuple[str, ...] = (
    "scratch that",
    "strike that",
    "no wait",
    "wait no",
    "actually no",
    "i mean",
    "sorry",
)

_DAY = re.compile(r"(?:mon|tues|wednes|thurs|fri|satur|sun)day", re.I)
_MONTH = re.compile(
    r"january|february|march|april|may|june|july|august|september|october|november|december",
    re.I,
)
_NUMBER = re.compile(r"([$£€¥₹]?)[+-]?\d+(?:[.,:]\d+)*(%?)")
_RECIPIENT = re.compile(r"\b(?:call|email|text|ask|to|with|from)$", re.I)
_INLINE_CORRECTION = re.compile(
    r"(?<!\S)(\S+) (?:i mean|no wait|wait no|actually no|sorry) "
    r"(?:make that )?(\S+?)(?=[,.;!?]?(?:\s|$))",
    re.I,
)

_KEY_COMMANDS: dict[str, str] = {
    "press enter": "enter",
    "hit enter": "enter",
    "press tab": "tab",
    "hit tab": "tab",
}


def normalize_whitespace(text: str) -> str:
    text = re.sub(r"[ \t]+", " ", text)
    # A dot followed by another character can be a path, dotfile or
    # decimal. Only strip isolated punctuation and collapse prose marks.
    text = re.sub(r" +([,.;!?])(?=\s|$)", r"\1", text)
    text = re.sub(r"([,;!?])(?:\s*\1)+(?=\s|$)", r"\1", text)
    text = re.sub(r"^\s*[,.;]+(?=\s|$)\s*", "", text)
    text = re.sub(r" *\n *", "\n", text)
    return text.strip()


def remove_fillers(text: str, fillers: Iterable[str] = FILLER_WORDS) -> str:
    """Remove standalone filler words, keeping surrounding punctuation sane."""
    pattern = "|".join(sorted((re.escape(f) for f in fillers), key=len, reverse=True))
    if not pattern:
        return text
    text = re.sub(
        rf"(?i)(?<![\w'./\\@=-])(?:{pattern})(?![\w'/\\@=-]|\.\w)[,.]?", "", text
    )
    return normalize_whitespace(text)


def _replace_tail(previous: str, correction: str) -> str | None:
    """Replace one unambiguous value, preserving the surrounding request."""
    correction = re.sub(r"(?i)^make that\s+", "", correction)
    prefix, space, old = previous.rstrip().rpartition(" ")
    new, _, rest = correction.partition(" ")
    if not old or not new:
        return None
    # A speaker may restart mid-sentence: "the notes go to John,
    # scratch that, go to Sarah". Keep the subject when at least
    # two words repeat and only the final word changes.
    lead, _, replacement = correction.rpartition(" ")
    if len(lead.split()) >= 2 and prefix.casefold().endswith(" " + lead.casefold()):
        return prefix + space + replacement
    old_number, new_number = _NUMBER.fullmatch(old), _NUMBER.fullmatch(new)
    if old_number and new_number:
        if not (new_number[1] or new_number[2]):
            correction = old_number[1] + new + old_number[2] + (" " + rest if rest else "")
    elif not (
        any(p.fullmatch(old) and p.fullmatch(new) for p in (_DAY, _MONTH))
        or (
            not rest
            and _RECIPIENT.search(prefix)
            and all(
                value.istitle() and len(value) > 1
                and not (_DAY.fullmatch(value) or _MONTH.fullmatch(value))
                for value in (old, new)
            )
        )
    ):
        return None
    return prefix + space + correction


def apply_backtracking(text: str, markers: Iterable[str] = BACKTRACK_MARKERS) -> str:
    """Honor explicit deletions and keep ambiguous corrections for review."""
    marker_list = sorted(markers, key=len, reverse=True)
    # Only punctuation at a word boundary can delimit a clause. A decimal
    # point or thousands separator belongs to the value being corrected.
    parts = re.split(r"([,.;!?](?=\s|$))", text) + [""]
    result: list[tuple[str, str]] = []
    i = 0
    while i < len(parts):
        seg, delim = parts[i:i + 2]
        i += 2
        stripped = seg.strip()
        lowered = stripped.lower()
        matched = next(
            (m for m in marker_list if lowered == m or lowered.startswith(m + " ")),
            None,
        )
        if matched is None:
            if stripped or delim:
                result.append((seg, delim))
            continue
        remainder = stripped[len(matched):].strip(" ,")
        following = not remainder and i < len(parts)
        replacement = parts[i].strip() if following else remainder
        previous = result[-1][0] if result else ""
        revised = _replace_tail(previous, replacement)
        if revised is not None:
            if following:
                delim = parts[i + 1]
                i += 2
            result[-1] = (revised, delim)
            continue
        if matched in ("i mean", "no wait", "wait no", "actually no", "sorry"):
            # A complete restart repeats the beginning of the request, as
            # in "send it Monday, no wait send it Friday". Avoid dropping a
            # clause for conversational uses such as "I mean business".
            beginning = previous.lower().split()[:2]
            if (
                len(beginning) < 2 or matched == "sorry"
                or beginning != replacement.lower().split()[:2]
            ):
                result.append((seg, delim))
                continue
        if result:
            result.pop()
        if remainder:
            result.append((" " + remainder, delim))
        # An empty remainder drops the marker segment and its delimiter too;
        # the replacement text arrives in the next segment.

    rebuilt = "".join(seg + delim for seg, delim in result)
    return normalize_whitespace(rebuilt)


def clean_transcript(
    text: str, fillers: Iterable[str] = FILLER_WORDS, *, language: str | None = None
) -> str:
    """Rule-based cleanup that runs before (or instead of) the LLM polish.

    Fillers are removed *before* backtracking: a filler segment between the
    retracted text and the marker ("email John, um, scratch that, ...") would
    otherwise be popped in place of the text being retracted.
    """
    # An unknown auto-detected language is unsafe for English-only rules.
    # "um" and "er", for instance, are everyday German words.
    if language and language.lower().split("-")[0] not in ("en", "english"):
        return normalize_whitespace(text)
    # Some recognizers omit commas. With no clause boundaries, only
    # replace adjacent values of the same kind and leave other speech alone.
    text = remove_fillers(text, fillers)
    text = _INLINE_CORRECTION.sub(lambda m: _replace_tail(m[1], m[2]) or m[0], text)
    return apply_backtracking(text)


@lru_cache(maxsize=4096)
def _phrase_pattern(text: str) -> re.Pattern[str]:
    """Reuse compiled expressions across dictations even for large glossaries."""
    escaped = re.escape(text).replace(r"\ ", r"\s+")
    return re.compile(rf"(?i)(?<!\w){escaped}(?!\w)")


def enforce_dictionary_detailed(text: str, terms: Iterable[str]) -> tuple[str, dict[str, int]]:
    """Rewrite case-insensitive matches of each term to its canonical form.

    Multi-word terms tolerate flexible whitespace, so ``"jispr   flow"``
    still becomes ``"JiSpr Flow"``. Matches respect word boundaries.

    Returns ``(text, counts)`` where ``counts`` maps each term to the number
    of substitutions performed for it; terms with zero matches are omitted.
    """
    counts: dict[str, int] = {}
    for term in terms:
        stripped = term.strip()
        if not stripped:
            continue
        # The term goes through a lambda (like expand_snippets), never as a
        # replacement template: a backslash in it ("AC\DC", "C:\Users") would
        # otherwise be parsed as a group reference/escape by re.subn.
        text, count = _phrase_pattern(stripped).subn(lambda _m, _t=stripped: _t, text)
        if count:
            counts[stripped] = counts.get(stripped, 0) + count
    return text, counts


def enforce_dictionary(text: str, terms: Iterable[str]) -> tuple[str, int]:
    """Rewrite case-insensitive matches of each term to its canonical form.

    Multi-word terms tolerate flexible whitespace, so ``"jispr   flow"``
    still becomes ``"JiSpr Flow"``. Matches respect word boundaries.

    Returns ``(text, count)`` where ``count`` is the number of substitutions
    performed across all terms. Thin wrapper around
    :func:`enforce_dictionary_detailed` for callers that only need the total.
    """
    text, counts = enforce_dictionary_detailed(text, terms)
    return text, sum(counts.values())


def snippet_matches(text: str, snippets: Mapping[str, str]) -> list[tuple[int, int, str]]:
    """Find non-overlapping triggers once, preferring the longest at each start."""
    candidates = [
        (match.start(), match.end(), trigger)
        for trigger in snippets if trigger.strip()
        for match in _phrase_pattern(trigger.strip()).finditer(text)
    ]
    matches = []
    for start, end, trigger in sorted(candidates, key=lambda m: (m[0], -m[1])):
        if not matches or start >= matches[-1][1]:
            matches.append((start, end, trigger))
    return matches


def expand_snippets(
    text: str, snippets: Mapping[str, str], variables: Callable[[str], str] | None = None
) -> tuple[str, int]:
    """Resolve only matched expansions, without interpreting their contents again."""
    matches = snippet_matches(text, snippets)
    parts: list[str] = []
    cursor = 0
    for start, end, trigger in matches:
        parts.append(text[cursor:start])
        expansion = snippets[trigger]
        parts.append(variables(expansion) if variables else expansion)
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts), len(matches)


def apply_dictation_commands(text: str) -> tuple[str, list[str]]:
    """Convert spoken formatting commands; return ``(text, trailing_key_actions)``.

    - ``"new line"`` / ``"newline"`` -> ``\\n``
    - ``"new paragraph"`` -> ``\\n\\n``
    - trailing ``"press enter"`` / ``"hit enter"`` -> an ``enter`` key action
      for the text sink to perform after inserting the text
    - a mid-text ``"press enter"`` becomes a plain newline
    """
    actions: list[str] = []
    key_pattern = "|".join(re.escape(k).replace(r"\ ", r"\s+") for k in _KEY_COMMANDS)

    # Peel key commands off the end (possibly several), outermost last. The
    # prefix eats a separating comma/space but leaves sentence periods alone.
    trailing = re.compile(rf"(?i)[,\s]*\b({key_pattern})\b[\s,.!?]*$")
    while True:
        match = trailing.search(text)
        if not match:
            break
        spoken = re.sub(r"\s+", " ", match.group(1).lower())
        actions.insert(0, _KEY_COMMANDS[spoken])
        text = text[: match.start()]

    # Remaining key commands mid-text become newlines.
    text = re.sub(rf"(?i)[,.]?\s*\b(?:{key_pattern})\b[,.]?\s*", "\n", text)
    text = re.sub(r"(?i)[,.]?\s*\bnew\s+paragraph\b[,.]?\s*", "\n\n", text)
    text = re.sub(r"(?i)[,.]?\s*\b(?:new\s+line|newline)\b[,.]?\s*", "\n", text)
    return normalize_whitespace(text), actions


# "add <1-4 words> to [the] dictionary" — the term is captured greedily up to
# the trailing "to (the) dictionary" so multi-word terms ("Kubernetes
# cluster") are captured whole rather than just their last word.
_ADD_TO_DICTIONARY_RE = re.compile(
    r"(?i)\badd\s+((?:\S+\s+){0,3}\S+)\s+to\s+(?:the\s+)?dictionary\b[.,!?]*"
)


def extract_dictionary_additions(text: str) -> tuple[str, list[str]]:
    """Pull spoken "add X to [the] dictionary" phrases out of ``text``.

    Returns ``(text, terms)``: ``terms`` lists each captured term (trimmed)
    in the order spoken, and the matched phrases are removed from ``text``
    with whitespace repaired via :func:`normalize_whitespace`. Multiple
    occurrences in the same utterance are all extracted. Pure rules — this
    runs whether or not LM Studio is reachable.
    """
    terms: list[str] = []

    def _capture(match: re.Match[str]) -> str:
        terms.append(match.group(1).strip())
        return " "

    text = _ADD_TO_DICTIONARY_RE.sub(_capture, text)
    return normalize_whitespace(text), terms


# "camel case <1-4 words>" / "snake case <1-4 words>" / "all caps <1-4 words>":
# the trigger is followed by up to four letters/digits-only words (greedy --
# always claims the maximum available run up to four, it does not try to
# guess where a "natural" phrase boundary is). This is a simple deterministic
# rule, not a language model, so the same trigger words used as ordinary
# language ("I like snake case better") will also convert -- a known,
# accepted false-positive risk for this MVP feature (see README).
_CODE_WORD = r"[A-Za-z0-9]+"
# Words are separated by spaces/tabs only, never newlines: this rule runs
# after `apply_dictation_commands`, so a newline here is a commanded
# "new line" boundary that the identifier must not swallow across.
_SPOKEN_CODE_RE = re.compile(
    rf"(?i)\b(camel case|snake case|all caps)[ \t]+"
    rf"((?:{_CODE_WORD}[ \t]+){{0,3}}{_CODE_WORD})"
)

# Continuous speech runs the converted phrase straight into whatever comes
# next ("snake case user id and then send it"), and the greedy word-run above
# doesn't know where the identifier "ends" -- it would happily fold "and
# then" into the token too. Post-filtering the matched words at the first of
# these connector/filler words keeps the conversion bounded to the identifier
# itself; everything from the connector onward is left as ordinary,
# unconverted text. Lowercase comparison only (spoken words, no punctuation).
_CODE_SYNTAX_CONNECTORS: frozenset[str] = frozenset(
    {
        "and", "then", "so", "but", "or", "with", "to", "for",
        "the", "a", "an", "is", "are", "was", "please",
    }
)


def _to_camel_case(words: list[str]) -> str:
    if not words:
        return ""
    return words[0].lower() + "".join(w.capitalize() for w in words[1:])


def _to_snake_case(words: list[str]) -> str:
    return "_".join(w.lower() for w in words)


def _to_all_caps(words: list[str]) -> str:
    return " ".join(w.upper() for w in words)


_SPOKEN_CODE_TRANSFORMS = {
    "camel case": _to_camel_case,
    "snake case": _to_snake_case,
    "all caps": _to_all_caps,
}


def apply_spoken_code_syntax(text: str) -> tuple[str, int]:
    """Convert spoken code-syntax phrases into literal code tokens.

    ``"camel case order total"`` -> ``"orderTotal"``; ``"snake case user
    id"`` -> ``"user_id"``; ``"all caps api key"`` -> ``"API KEY"``. Each
    trigger phrase (case-insensitive) is followed by 1-4 words made up of
    letters/digits only. Multiple occurrences in the same text are all
    converted.

    The matched word-run stops at the first common connector/filler word
    (see :data:`_CODE_SYNTAX_CONNECTORS`), so "snake case user id and then
    send it" converts only "user id" and leaves "and then send it" as plain
    text. If every word in the window is itself a connector (e.g. "snake
    case and"), there is nothing to convert -- the whole phrase, trigger
    included, is left exactly as spoken.

    Returns ``(text, count)`` where ``count`` is the number of phrases
    converted.
    """
    count = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal count
        words = match.group(2).split()
        boundary = next(
            (i for i, w in enumerate(words) if w.lower() in _CODE_SYNTAX_CONNECTORS),
            len(words),
        )
        if boundary == 0:
            return match.group(0)
        transform = _SPOKEN_CODE_TRANSFORMS[match.group(1).lower()]
        count += 1
        converted = transform(words[:boundary])
        remainder = " ".join(words[boundary:])
        return f"{converted} {remainder}" if remainder else converted

    text = _SPOKEN_CODE_RE.sub(_replace, text)
    return normalize_whitespace(text), count
