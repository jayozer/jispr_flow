"""Resolve only the dynamic placeholders in explicitly configured snippets."""

from __future__ import annotations

import re
from datetime import datetime


def expand_variables(template: str) -> str:
    now = datetime.now()

    def value(match: re.Match[str]) -> str:
        key = match.group(1)
        if key == "date":
            return now.date().isoformat()
        if key == "time":
            return now.strftime("%H:%M")
        try:
            import pyperclip

            text = pyperclip.paste()
            if isinstance(text, str) and len(text) <= 32_000:
                return text
        except Exception:
            pass
        return match.group(0)

    return re.sub(r"\{(date|time|clipboard)\}", value, template)
