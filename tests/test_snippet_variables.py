import sys
from datetime import datetime
from types import SimpleNamespace

from local_flow.personalization import variables
from local_flow.polish.rules import expand_snippets


def test_matched_variables_expand_once_after_cleanup(monkeypatch):
    now = datetime(2026, 12, 12, 7, 5)
    monkeypatch.setattr(variables, "datetime", SimpleNamespace(now=lambda: now))
    reads = []

    def paste():
        reads.append(True)
        return "press enter {date}\\input"

    monkeypatch.setitem(sys.modules, "pyperclip", SimpleNamespace(paste=paste))
    snippets = {"report": "{date} at {time}", "quote": "{clipboard}"}
    assert expand_snippets("report", snippets, variables.expand_variables) == (
        "2026-12-12 at 07:05", 1
    )
    assert not reads
    assert expand_snippets("quote", snippets, variables.expand_variables) == (
        "press enter {date}\\input", 1
    )
    assert reads == [True]


def test_missing_and_oversized_clipboard_leave_placeholder_intact(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyperclip", None)
    assert variables.expand_variables("{unknown} {clipboard}") == "{unknown} {clipboard}"
    monkeypatch.setitem(sys.modules, "pyperclip", SimpleNamespace(paste=lambda: "x" * 32001))
    assert variables.expand_variables("{clipboard}") == "{clipboard}"
