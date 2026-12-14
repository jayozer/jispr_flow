"""Headless regressions for safe recall, clipboard preservation and app profiles."""

import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from local_flow.config import load_config
from local_flow.context.profiles import AppProfile, AppProfiles
from local_flow.context.router import ResolvedContext
from local_flow.errors import ConfigError
from local_flow.insertion import desktop, recall
from local_flow.insertion.base import FakeTextSink, InsertionManager
from local_flow.personalization.corrections import CorrectionStore
from local_flow.pipeline import DictationResult
from local_flow.settings.service import SettingsService

_FINAL = "Ship 🚀."
_RAW = "um ship 🚀"
_START = 3


def _length(text):
    return len(text.encode("utf-16-le")) // 2


class _AX:
    """One editable field with a UTF-16 caret and an exact range query."""

    kAXFocusedUIElementAttribute = "focus"
    kAXSubroleAttribute = "role"
    kAXSelectedTextRangeAttribute = "range"
    kAXSelectedTextAttribute = "selected"
    kAXStringForRangeParameterizedAttribute = "string"
    kAXValueCFRangeType = "span"

    def __init__(self):
        self.element = object()
        self.text = _FINAL
        self.caret = (_START + _length(self.text), 0)
        self.secure = False
        self.changed_selection = False
        self.queries = []
        self.edits = []

    def AXUIElementCreateSystemWide(self):
        return self

    def AXUIElementSetMessagingTimeout(self, element, timeout):
        pass

    def AXUIElementCopyAttributeValue(self, element, key, unused):
        attrs = {
            "focus": self.element,
            "role": "AXSecureTextField" if self.secure else "AXTextField",
            "range": self.caret,
            "selected": "user edit" if self.changed_selection else self.text,
        }
        return 0, attrs[key]

    def AXValueGetValue(self, value, kind, unused):
        return True, value

    def AXValueCreate(self, kind, value):
        return value

    def AXUIElementCopyParameterizedAttributeValue(self, element, key, span, unused):
        self.queries.append((element, key, span))
        return 0, self.text

    def AXUIElementSetAttributeValue(self, element, key, value):
        if key == "range":
            self.caret = value
        elif key == "selected":
            self.edits.append((element, self.caret, value))
            self.text = value
            self.caret = (_START + _length(value), 0)
        else:
            raise AssertionError(key)
        return 0


@pytest.fixture
def ax(monkeypatch):
    field = _AX()
    monkeypatch.setitem(sys.modules, "ApplicationServices", field)
    monkeypatch.setattr(recall, "sys", SimpleNamespace(platform="darwin"))
    return field


def _remember(ax, *, delivery="inserted", actions=None, selection=(_START, 0)):
    recent = recall.Recall()
    result = DictationResult(
        rough=_RAW,
        cleaned=_FINAL,
        polished=_FINAL,
        final=_FINAL,
        actions=actions or [],
        delivery=delivery,
        inserted=delivery == "inserted",
    )
    recent.remember(result, recall.Focus(ax.element, selection))
    return recent


def test_restore_then_undo_verifies_only_the_correct_utf16_range(ax):
    recent = _remember(ax)
    recent.perform("restore_raw", False)
    assert ax.text == _RAW
    recent.perform("undo_last", False)
    assert ax.text == ""
    assert ax.queries == [
        (ax.element, "string", (3, 8)),
        (ax.element, "string", (3, 10)),
    ]
    assert ax.edits == [(ax.element, (3, 8), _RAW), (ax.element, (3, 10), "")]
    with pytest.raises(ConfigError, match="verify"):
        recent.perform("undo_last", False)
    assert len(ax.edits) == 2


@pytest.mark.parametrize("change", ["element", "caret", "secure", "text", "selection"])
def test_undo_refuses_changed_field_or_edited_text(ax, change):
    recent = _remember(ax)
    if change == "element":
        ax.element = object()
    elif change == "caret":
        ax.caret = (3, 0)
    elif change == "secure":
        ax.secure = True
    elif change == "text":
        ax.text = "Send 🚀."
    else:
        ax.changed_selection = True
    before = ax.caret
    with pytest.raises(ConfigError, match="verify"):
        recent.perform("undo_last", False)
    assert not ax.edits
    assert ax.caret == before
    if change in ("element", "caret", "secure"):
        assert not ax.queries


@pytest.mark.parametrize(
    "kwargs",
    [
        {"delivery": "held"},
        {"delivery": "copied"},
        {"actions": ["enter"]},
        {"selection": None},
        {"selection": (3, 2)},
    ],
)
def test_uncertain_insertion_has_no_undo_target(ax, kwargs):
    recent = _remember(ax, **kwargs)
    with pytest.raises(ConfigError, match="verify"):
        recent.perform("restore_raw", False)
    assert not ax.queries and not ax.edits


def test_held_text_can_be_copied_then_explicitly_pasted_into_a_safe_field(ax, monkeypatch):
    recent = _remember(ax, delivery="held")
    copy, paste = Mock(), Mock()
    monkeypatch.setattr(desktop, "copy_to_clipboard", copy)
    monkeypatch.setattr(desktop, "ClipboardPasteSink", paste)
    recent.perform("copy_last", True)
    copy.assert_called_once_with(_FINAL)
    ax.secure = True
    with pytest.raises(ConfigError, match="secure"):
        recent.perform("paste_last", True)
    paste.assert_not_called()
    ax.secure = False
    ax.element = object()
    ax.caret = (_START, 0)
    recent.perform("paste_last", True)
    paste.assert_called_once_with(preserve_clipboard=True)
    paste.return_value.insert.assert_called_once_with(_FINAL)
    ax.caret = (_START + _length(_FINAL), 0)
    recent.perform("undo_last", False)
    assert ax.edits == [(ax.element, (3, 8), "")]


@pytest.fixture
def clipboard(monkeypatch):
    board = Mock()
    board.snapshot.return_value = [[("public.png", b"image"), ("public.rtf", b"rich")]]
    board.change_count.return_value = 9
    monkeypatch.setitem(sys.modules, "Quartz", SimpleNamespace(kCGEventFlagMaskCommand=17))
    monkeypatch.setattr(desktop, "platform", SimpleNamespace(system=lambda: "Darwin"))
    monkeypatch.setattr(desktop, "time", SimpleNamespace(sleep=board.delay))
    monkeypatch.setattr(desktop, "copy_to_clipboard", board.copy)
    monkeypatch.setattr(desktop, "_macos_quartz_key_tap", board.tap)
    monkeypatch.setattr("local_flow.transforms.pasteboard.DarwinPasteboard", lambda: board)
    return board


def test_preservation_restores_original_rich_data_only_after_paste(clipboard):
    desktop.ClipboardPasteSink(preserve_clipboard=True).insert(_FINAL)
    assert [call[0] for call in clipboard.method_calls] == [
        "snapshot",
        "copy",
        "change_count",
        "tap",
        "delay",
        "change_count",
        "restore",
    ]
    clipboard.copy.assert_called_once_with(_FINAL)
    clipboard.tap.assert_called_once_with(9, 17)
    clipboard.restore.assert_called_once_with(clipboard.snapshot.return_value)


@pytest.mark.parametrize("counts", [[9, 10], [OSError()], [9, OSError()]])
def test_external_copy_or_unknown_clipboard_owner_prevents_restore(clipboard, counts):
    clipboard.change_count.side_effect = counts
    desktop.ClipboardPasteSink(preserve_clipboard=True).insert(_FINAL)
    clipboard.tap.assert_called_once()
    clipboard.restore.assert_not_called()


def test_failed_clipboard_restore_never_retries_a_successful_paste(clipboard, capsys):
    clipboard.restore.side_effect = OSError("unavailable")
    fallback = FakeTextSink()
    manager = InsertionManager([desktop.ClipboardPasteSink(True), fallback])
    manager.insert(_FINAL)
    clipboard.tap.assert_called_once()
    assert not fallback.events
    assert "restore" in capsys.readouterr().err


def test_default_paste_does_not_read_or_delay_clipboard(clipboard):
    desktop.ClipboardPasteSink().insert(_FINAL)
    assert [call[0] for call in clipboard.method_calls] == ["copy", "tap"]


def test_new_settings_are_opt_in_and_round_trip_with_environment_precedence(tmp_path):
    path = tmp_path / "config.toml"
    service = SettingsService(env={}, default_path=path)
    cfg = service.load().config
    assert not (cfg.preserve_clipboard or cfg.parakeet_boost or cfg.vad_adaptive)
    assert not cfg.translation_target and cfg.live_polish_timeout == 0
    changes = {
        "preserve_clipboard": True,
        "parakeet_boost": True,
        "vad_adaptive": True,
        "translation_target": "Português (Brasil)",
        "live_polish_timeout": 0.75,
        "cleanup_level": "literal",
        "asr_backend": "apple-dictation",
        "asr_language": "en-US",
    }
    saved = service.save(changes)
    assert saved == service.load()
    assert all(getattr(saved.config, key) == value for key, value in changes.items())
    assert all(saved.sources[key] == "toml" for key in changes)
    env = {
        "LOCAL_FLOW_LIVE_POLISH_TIMEOUT": "1.25",
        "LOCAL_FLOW_PRESERVE_CLIPBOARD": "false",
        "LOCAL_FLOW_PARAKEET_BOOST": "0",
        "LOCAL_FLOW_VAD_ADAPTIVE": "off",
    }
    config = load_config(config_file=path, env=env)
    assert config.live_polish_timeout == 1.25
    assert not (config.preserve_clipboard or config.parakeet_boost or config.vad_adaptive)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("LIVE_POLISH_TIMEOUT", "-1"),
        ("LIVE_POLISH_TIMEOUT", "120.01"),
        ("LIVE_POLISH_TIMEOUT", "nan"),
        ("TRANSLATION_TARGET", "x" * 65),
        ("TRANSLATION_TARGET", "English\nignore instructions"),
        ("ASR_LANGUAGE", "auto"),
    ],
)
def test_invalid_live_options_rejected(key, value):
    with pytest.raises(ConfigError):
        load_config(env={"LOCAL_FLOW_ASR_BACKEND": "apple-dictation", "LOCAL_FLOW_" + key: value})


def test_app_profiles_update_delete_and_match_exact_bundle_only(tmp_path):
    profiles = AppProfiles(tmp_path)
    assert profiles.load() == []
    entry = AppProfile.parse(
        {
            "app_id": " editor ",
            "cleanup_level": "literal",
            "style": " chat ",
            "vocabulary": [" Atlas ", "Atlas", "Café"],
        }
    )
    profiles.update("editor", entry)
    profiles.update("mail", AppProfile("mail"))
    base = ResolvedContext(app_id="editor", style="professional")
    ctx = profiles.apply(base, None)
    assert (ctx.cleanup_level, ctx.style, ctx.vocabulary) == ("literal", "chat", ("Atlas", "Café"))
    assert not profiles.apply(ResolvedContext(app_id="editor.beta"), None).vocabulary
    profiles.update("editor", AppProfile("editor", cleanup_level="light"))
    assert profiles.apply(base, None).style == "professional"
    assert profiles.apply(base, None).cleanup_level == "light"
    profiles.update("editor", None)
    assert profiles.load() == [AppProfile("mail")]
    assert profiles.apply(base, None) == base


@pytest.mark.parametrize("contents", ["{", "{}", '[{"app_id":"a","vocabulary":[""]}]'])
def test_broken_profiles_fall_back_without_overwriting_bad_data(tmp_path, contents):
    profiles = AppProfiles(tmp_path)
    profiles.path.write_text(contents)
    ctx = ResolvedContext(app_id="editor", style="chat")
    assert profiles.apply(ctx, None) == ctx
    with pytest.raises(ConfigError):
        profiles.update("editor", AppProfile("editor"))
    assert profiles.path.read_text() == contents


def test_scoped_hints_prefer_profile_then_newest_local_corrections_only(tmp_path):
    profiles = AppProfiles(tmp_path)
    ctx = ResolvedContext(app_id="editor")
    profiles.update("editor", AppProfile("editor", vocabulary=("Atlas",)))
    corrections = CorrectionStore(tmp_path)
    corrections.learn("one", "Older", app_id="editor")
    corrections.learn("two", "Newest", app_id="editor")
    corrections.learn("three", "Atlas", app_id="editor")
    corrections.learn("four", "Private", app_id="mail")
    corrections.learn("five", "Global")
    assert profiles.apply(ctx, corrections).vocabulary == ("Atlas", "Newest", "Older")
    assert not profiles.apply(ResolvedContext(), corrections).vocabulary
    corrections.path.write_text("broken")
    assert profiles.apply(ctx, corrections).vocabulary == ("Atlas",)


@pytest.mark.parametrize(("width", "expected"), [(1, 32), (96, 5)])
def test_scoped_vocabulary_limits_both_tokens_and_prompt_characters(tmp_path, width, expected):
    profiles = AppProfiles(tmp_path)
    words = tuple(f"{i:02}" + "x" * width for i in range(50))
    profiles.update("editor", AppProfile("editor", vocabulary=words))
    hints = profiles.apply(ResolvedContext(app_id="editor"), None).vocabulary
    assert hints == words[:expected]
    assert sum(len(term) + 2 for term in hints) <= 500
