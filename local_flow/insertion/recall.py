"""Session-only recall and conservative macOS replacement of an exact insertion."""

from __future__ import annotations

import sys
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING

from local_flow.errors import ConfigError
from local_flow.personalization.corrections import MAX_REVIEW_CHARS

if TYPE_CHECKING:
    from local_flow.pipeline import DictationResult


@dataclass(frozen=True)
class Focus:
    element: object | None = None
    selection: tuple[int, int] | None = None
    secure: bool = False

    def matches(self, current: Focus) -> bool:
        if current.secure or self.secure:
            return False
        if self.element is None:
            return True
        return self.element == current.element and (
            self.selection is None or self.selection == current.selection
        )


def focused_field() -> Focus:
    """Capture field identity and UTF-16 selection, never the full field contents."""
    if sys.platform != "darwin":
        return Focus()
    try:
        import ApplicationServices as ax

        system = ax.AXUIElementCreateSystemWide()
        ax.AXUIElementSetMessagingTimeout(system, 0.05)
        err, element = ax.AXUIElementCopyAttributeValue(
            system, ax.kAXFocusedUIElementAttribute, None
        )
        if err or element is None:
            return Focus()
        ax.AXUIElementSetMessagingTimeout(element, 0.05)
        _, role = ax.AXUIElementCopyAttributeValue(element, ax.kAXSubroleAttribute, None)
        if role == "AXSecureTextField":
            return Focus(secure=True)
        err, value = ax.AXUIElementCopyAttributeValue(
            element, ax.kAXSelectedTextRangeAttribute, None
        )
        if not err and value is not None:
            ok, span = ax.AXValueGetValue(value, ax.kAXValueCFRangeType, None)
            if ok and span[0] >= 0 and span[1] >= 0:
                return Focus(element, (int(span[0]), int(span[1])))
        return Focus(element)
    except Exception:
        return Focus()


def _replace_exact(original: Focus, expected: str, replacement: str) -> bool:
    """Never synthesize Undo or backspaces. Only touch a known, verified range."""
    if original.element is None or original.selection is None or original.selection[1] != 0:
        return False
    start = original.selection[0]
    length = len(expected.encode("utf-16-le")) // 2
    caret = Focus(original.element, (start + length, 0))
    if not caret.matches(focused_field()):
        return False
    try:
        import ApplicationServices as ax

        element = original.element
        span = ax.AXValueCreate(ax.kAXValueCFRangeType, (start, length))
        err, value = ax.AXUIElementCopyParameterizedAttributeValue(
            element, ax.kAXStringForRangeParameterizedAttribute, span, None
        )
        if err or value != expected or not caret.matches(focused_field()):
            return False
        if ax.AXUIElementSetAttributeValue(element, ax.kAXSelectedTextRangeAttribute, span):
            return False
        # The field could have changed or refused selection.
        err, value = ax.AXUIElementCopyAttributeValue(element, ax.kAXSelectedTextAttribute, None)
        selected = Focus(element, (start, length))
        if not err and value == expected and selected.matches(focused_field()):
            if not ax.AXUIElementSetAttributeValue(
                element, ax.kAXSelectedTextAttribute, replacement
            ):
                return True
        if selected.matches(focused_field()):
            ax.AXUIElementSetAttributeValue(
                element,
                ax.kAXSelectedTextRangeAttribute,
                ax.AXValueCreate(ax.kAXValueCFRangeType, caret.selection),
            )
    except Exception:
        return False
    return False


class Recall:
    """The latest text survives a pause, never a process restart."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last: tuple[str, str, Focus] | None = None

    def remember(self, result: DictationResult, focus: Focus) -> None:
        with self._lock:
            self._last = None
            if not result.final or max(len(result.final), len(result.rough)) > MAX_REVIEW_CHARS:
                return
            if result.delivery != "inserted" or result.actions:
                focus = Focus()
            self._last = (result.final, result.rough, focus)

    def perform(self, command: str, preserve_clipboard: bool) -> str:
        from local_flow.insertion.desktop import ClipboardPasteSink, copy_to_clipboard

        with self._lock:
            if self._last is None:
                raise ConfigError("No recent dictation is available in this session.")
            final, raw, focus = self._last
            if command == "copy_last":
                copy_to_clipboard(final)
                return "Copied the last dictation."
            if command == "paste_last":
                target = focused_field()
                if target.secure:
                    raise ConfigError("Choose a non-secure text field first.")
                ClipboardPasteSink(preserve_clipboard=preserve_clipboard).insert(final)
                self._last = final, raw, target
                return "Sent the last dictation to the focused app."
            if command not in ("restore_raw", "undo_last"):
                raise ConfigError("Unknown recall action.")
            restore = command == "restore_raw"
            if restore and not raw:
                raise ConfigError("The original transcript is unavailable.")
            if not _replace_exact(focus, final, raw if restore else ""):
                raise ConfigError(
                    "Could not verify the original insertion. Place the caret directly "
                    "after the unchanged text in its original field or use Copy Last."
                )
            self._last = (raw, raw, focus) if restore else (final, raw, Focus())
            return "Restored the original transcript." if restore else "Removed the last dictation."
