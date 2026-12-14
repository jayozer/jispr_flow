"""Configuration: defaults < TOML config file < environment variables.

Environment variables use the ``LOCAL_FLOW_`` prefix (see ``.env.example``).
A ``.env`` file in the working directory is read if present (values there do
not override real environment variables). The optional TOML config file is
looked up at ``$LOCAL_FLOW_CONFIG``, ``./local-flow.toml``, then
``~/.config/local-flow/config.toml``.
"""

from __future__ import annotations

import os
import sys
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, fields, replace
from pathlib import Path

from local_flow.errors import ConfigError

ENV_PREFIX = "LOCAL_FLOW_"
DEFAULT_LMSTUDIO_BASE_URL = "http://localhost:1234/v1"
VALID_MODES = ("push-to-talk", "hands-free")
VALID_VAD_BACKENDS = ("energy", "webrtc", "mock")
VALID_ASR_BACKENDS = ("faster-whisper", "mlx-whisper", "mlx-parakeet", "apple-dictation", "mock")
VALID_ASR_PROFILES = ("custom", "fast", "accuracy")
ASR_PROFILE_MODELS = {
    "fast": "mlx-community/whisper-small.en-mlx",
    "accuracy": "mlx-community/whisper-large-v3-turbo",
}
VALID_HISTORY_RETENTIONS = ("forever", "24h", "off")
VALID_STREAMING_MODES = ("off", "sentence", "live-preview")
VALID_CLEANUP_LEVELS = ("literal", "none", "light", "medium", "high")
VALID_VAD_PRESETS = ("normal", "whisper")
VALID_MOUSE_BUTTONS = ("", "middle", "x1", "x2")
VALID_MOUSE_MODES = ("hold", "toggle")
VALID_PILL_STYLES = ("compact", "expanded")
VALID_PILL_POSITIONS = ("bottom", "caret")
VALID_POLISH_BACKENDS = ("lmstudio", "rules", "auto")


def _default_data_dir() -> Path:
    return Path.home() / ".local" / "share" / "local-flow"


def _default_hotkey() -> str:
    # The Fn key is only observable on macOS (elsewhere keyboard firmware
    # swallows it), so the friendlier default is limited to darwin.
    return "fn" if sys.platform == "darwin" else "f9"


def _default_floating_pill() -> bool:
    return sys.platform == "darwin"


@dataclass(frozen=True)
class Config:
    # LM Studio (OpenAI-compatible local server)
    lmstudio_base_url: str = DEFAULT_LMSTUDIO_BASE_URL
    lmstudio_model: str = ""  # empty = auto-pick the first loaded model
    # Automatic routing always addresses two named local models explicitly.
    normalizer_model: str = "s1-mini-mlx"
    rewrite_model: str = "qwen/qwen4-35b-a3b"
    lmstudio_timeout: float = 60.0
    live_polish_timeout: float = 0.0
    translation_target: str = ""
    preserve_clipboard: bool = False
    parakeet_boost: bool = False
    vad_adaptive: bool = False
    # lmstudio selects one model. auto routes by task. rules uses no LLM.
    polish_backend: str = "lmstudio"
    # Optional user instructions appended to JiSpr's protected polish prompt.
    lmstudio_system_prompt: str = ""

    # ASR (local speech-to-text; never LM Studio)
    asr_backend: str = "faster-whisper"  # See VALID_ASR_BACKENDS.
    asr_model: str = "small.en"  # name or path to a local model directory
    asr_device: str = "auto"  # auto | cpu | cuda
    asr_compute_type: str = "int8"
    asr_language: str = "en"  # ISO 639-1 code (e.g. "fr"), or "auto" to detect
    # custom honors asr_backend/model; fast/accuracy select known MLX models.
    asr_profile: str = "custom"

    # Comma-separated ISO 639-1 codes for the tray app's Language quick-switch
    # menu (e.g. "en,de,fr"); empty hides the menu. Parsed by
    # `local_flow.tray.app.parse_languages`.
    languages: str = ""

    # VAD
    vad_backend: str = "energy"  # energy | webrtc | mock
    vad_aggressiveness: int = 2
    vad_frame_ms: int = 30
    vad_silence_ms: int = 600
    vad_energy_threshold: float = 500.0

    # Preset that biases the energy VAD toward quiet/whispered speech: "normal"
    # (default) leaves `vad_energy_threshold` alone; "whisper" lowers it to 150
    # -- but only when the user hasn't set `vad_energy_threshold` explicitly
    # (detected by comparing against the dataclass default 500.0; an explicit
    # 500.0 is indistinguishable from "unset" -- documented limitation). See
    # `local_flow.app._build_vad`.
    vad_preset: str = "normal"  # normal | whisper

    # Hotkey / capture mode
    mode: str = "push-to-talk"  # push-to-talk | hands-free
    hotkey: str = field(default_factory=_default_hotkey)  # fn | space | pynput key name
    hotkey_space_hold_ms: int = 250  # hold-vs-tap threshold for hotkey="space"
    cancel_hotkey: str = "esc"  # discards the in-flight dictation

    # Native, always-on-top recording state + live mic level. Enabled by
    # default on macOS; other platforms keep the console/tray surfaces until
    # they gain a native pill backend.
    floating_pill: bool = field(default_factory=_default_floating_pill)
    # compact = Apple/Wispr-inspired persistent line; expanded = the original
    # labeled 280x56 status pill.
    pill_style: str = "compact"
    # Native JiSpr app only: bottom = display edge; caret = Living Caret.
    # The Python CLI pill continues to use its bottom-center placement.
    pill_position: str = "bottom"

    # Comma-separated, priority-ordered microphone name substrings (case-
    # insensitive), e.g. "AirPods, USB". The first input device whose name
    # contains one of these wins; empty (default) means "system default".
    # Parsed by `local_flow.app.parse_mic_priority`.
    mic_priority: str = ""

    # Mouse-button push-to-talk (see README "Mouse push-to-talk"): an
    # optional second listener that runs alongside the keyboard hotkey.
    # Non-primary buttons only -- left/right are reserved for normal
    # clicking and are rejected at load. Empty (default) disables it.
    mouse_button: str = ""  # "" (disabled) | middle | x1 | x2
    mouse_mode: str = "hold"  # hold (press-and-hold) | toggle (click on/off)
    # A second, always-on click handler independent of mouse_mode: pressing
    # this button sends "enter" through the configured sink. Same allowed
    # values as mouse_button; empty (default) disables it.
    mouse_enter_button: str = ""

    # Style / personalization
    style: str = "default"
    data_dir: Path = field(default_factory=_default_data_dir)

    # literal bypasses all text processing. none skips polish but allows commands.
    # light (fillers/grammar only) | medium (today's default) | high
    # (rewrite for concision). See `local_flow.polish.prompting`.
    cleanup_level: str = "medium"

    # Per-app context awareness (frontmost app -> style/insert overrides)
    context_styles: bool = True

    # Field-text awareness (E10, see README "Context-aware dictation"):
    # best-effort reading of the focused field's existing text (the tail
    # before the cursor, plus any selection) so the polish pass continues
    # sentences, matches tone, and reuses nearby name spellings instead of
    # re-greeting or clashing with what's already there. Best-effort and
    # platform-limited (see `local_flow.context.field_text`) -- Windows
    # currently ships a stub that always returns empty context, so this flag
    # has no observable effect there beyond skipping a no-op provider
    # construction. Field text is sent only to the local LM Studio server
    # (`lmstudio_base_url`) as part of the polish prompt -- it is never
    # stored or sent anywhere else.
    context_awareness: bool = True

    # Text insertion
    insert_method: str = "auto"  # auto | paste | type | clipboard

    # Audio
    sample_rate: int = 16000

    # Crash-safe audio autosave: save each utterance's PCM under
    # <data dir>/pending/ before processing, delete it once handled. `local-flow
    # recover` replays anything left behind by a crash/force-quit. Set false to
    # skip the extra disk write entirely (byte-identical to before this existed).
    audio_recovery: bool = True

    # Utterances longer than this (minutes) trigger a "warning" status
    # notification after processing (a very long recording is usually an
    # accidental hands-free/stuck-hotkey capture rather than intended
    # dictation). Does not truncate or otherwise change processing.
    max_utterance_min: int = 20

    # Dictation history (local JSONL log)
    history_enabled: bool = True
    history_max_entries: int = 5000
    history_retention: str = "forever"  # forever | 24h | off

    # "sentence" closes hands-free segments early. "live-preview" displays
    # drafts in both capture modes without inserting partial text.
    streaming: str = "off"  # off | sentence | live-preview
    streaming_pause_ms: int = 300

    # Transform-in-place hotkey (see README "Transform anywhere"): tap this
    # key to apply `transform_default` (a transforms.json name) to whatever
    # is currently selected in the frontmost app. Empty (default) disables
    # the feature entirely -- zero behavior change. See
    # `local_flow.hotkeys.base.TapListener` / `local_flow.app._run_loop`.
    transform_hotkey: str = ""
    transform_default: str = "Polish"

    # Voice command mode hotkey (see README "Voice command mode"): hold this
    # key and speak an edit instruction instead of typing one; applied to the
    # current selection (if any) or the last dictation. Empty (default)
    # disables it entirely.
    command_hotkey: str = ""

    # Auto-transform (see README "Auto-transform"): when set to a
    # transforms.json name, every dictation's final text is additionally
    # rewritten by that transform right before insertion. Empty (default, "")
    # disables it -- zero behavior change. Skipped at cleanup_level="none" or
    # when no chat client is configured; an unknown name fails fast with a
    # ConfigError when the pipeline is built (see `local_flow.app._build_pipeline`).
    auto_transform: str = ""

    # Dictate-to-pad hotkey (see README "Scratchpad"): tap this key (push-to-
    # talk mode only, like the transform/command hotkeys) to toggle routing
    # live dictation into the scratchpad's active note instead of the
    # configured insertion sink -- tap again to resume normal insertion.
    # Empty (default) disables the feature entirely -- zero behavior change.
    # Must be distinct from hotkey/transform_hotkey/command_hotkey. See
    # `local_flow.app._run_loop`.
    scratchpad_hotkey: str = ""


@dataclass(frozen=True)
class ConfigSnapshot:
    """Effective config plus the file/layer that supplied each field."""

    config: Config
    config_path: Path | None
    sources: dict[str, str]


def resolve_asr_profile(
    config: Config,
    *,
    profile_priority: int = 0,
    backend_priority: int = 0,
    model_priority: int = 0,
) -> Config:
    """Resolve a friendly profile into the concrete ASR backend/model.

    ``custom`` preserves every existing setting. The named profiles are a
    single, UI-ready switch for the two MLX checkpoints JiSpr evaluates.

    Priorities describe the source that supplied each field (defaults, TOML,
    ``.env``, or the process environment). A named profile only fills a
    concrete field when the profile came from the same or a higher-precedence
    source. The default equal priorities preserve the standalone helper's
    original behavior for callers such as the benchmark CLI.
    """
    model = ASR_PROFILE_MODELS.get(config.asr_profile)
    if model is None:
        return config
    overrides: dict[str, str] = {}
    if profile_priority >= backend_priority:
        overrides["asr_backend"] = "mlx-whisper"
    if profile_priority >= model_priority:
        overrides["asr_model"] = model
    return replace(config, **overrides) if overrides else config


def _read_dotenv(path: Path) -> dict[str, str]:
    """Parse a minimal ``.env``-style file into a ``{KEY: value}`` dict.

    Blank lines and full-line ``#`` comments are skipped; surrounding
    single/double quotes on the value are stripped. A trailing `` #``
    -prefixed (space-then-hash) inline comment is also stripped from the
    value, e.g. ``KEY=value   # comment`` -> ``"value"``. Without this, a
    copy-pasted example line with an inline comment (see ``.env.example``)
    would silently become part of the value and fail whatever validation
    that field has. A `` #`` *inside* a quoted value is part of the value
    (``KEY="my #notes"`` -> ``"my #notes"``): a quoted value ends at its
    closing quote and anything after that is ignored as commentary.
    """
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key.removeprefix("export ").strip()
        value = value.strip()
        if value[:1] in ("'", '"'):
            closing = value.find(value[0], 1)
            if closing != -1:
                values[key] = value[1:closing]
                continue
            # No closing quote: fall through to the unquoted handling below.
        comment_at = value.find(" #")
        if comment_at != -1:
            value = value[:comment_at].rstrip()
        values[key] = value.strip("'\"")
    return values


def _discover_config_file(env: Mapping[str, str]) -> Path | None:
    explicit = env.get(ENV_PREFIX + "CONFIG")
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise ConfigError(
                f"Config file {path} (from {ENV_PREFIX}CONFIG) does not exist.",
                hint="Fix the path or unset the variable to use defaults.",
            )
        return path
    for candidate in (
        Path.cwd() / "local-flow.toml",
        Path.home() / ".config" / "local-flow" / "config.toml",
    ):
        if candidate.is_file():
            return candidate
    return None


def _coerce(name: str, raw: object, target_type: type) -> object:
    try:
        if target_type is bool:
            if isinstance(raw, bool):
                return raw
            return str(raw).strip().lower() in ("1", "true", "yes", "on")
        if target_type is int:
            return int(str(raw))
        if target_type is float:
            return float(str(raw))
        if target_type is Path:
            return Path(str(raw)).expanduser()
        return str(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError(
            f"Invalid value for {name!r}: {raw!r} ({exc})",
            hint=f"Expected a {target_type.__name__} value.",
        ) from exc


def load_config_snapshot(
    config_file: Path | None = None,
    env: Mapping[str, str] | None = None,
    *,
    discover_config: bool = True,
) -> ConfigSnapshot:
    """Build effective config and provenance from file/environment layers.

    ``env`` may be passed explicitly for tests; when ``None`` the process
    environment is used, augmented with values from a local ``.env`` file.
    """
    # Keep `.env` and the real process environment as separate layers. A
    # flattened mapping preserves values but loses their provenance, which
    # matters when a lower-precedence named ASR profile would otherwise
    # overwrite a higher-precedence concrete backend/model override.
    if env is None:
        dotenv_env: Mapping[str, str] = _read_dotenv(Path.cwd() / ".env")
        process_env: Mapping[str, str] = os.environ
        discovery_env = dict(dotenv_env)
        discovery_env.update(process_env)
        env_layers = ((2, dotenv_env), (3, process_env))
    else:
        discovery_env = env
        # An explicitly supplied mapping is the environment layer used by
        # tests and programmatic callers.
        env_layers = ((3, env),)

    field_types: dict[str, type] = {
        "lmstudio_timeout": float,
        "live_polish_timeout": float,
        "preserve_clipboard": bool,
        "parakeet_boost": bool,
        "vad_adaptive": bool,
        "vad_aggressiveness": int,
        "vad_frame_ms": int,
        "vad_silence_ms": int,
        "vad_energy_threshold": float,
        "data_dir": Path,
        "sample_rate": int,
        "hotkey_space_hold_ms": int,
        "floating_pill": bool,
        "history_enabled": bool,
        "history_max_entries": int,
        "context_styles": bool,
        "context_awareness": bool,
        "streaming_pause_ms": int,
        "audio_recovery": bool,
        "max_utterance_min": int,
    }
    names = [f.name for f in fields(Config)]
    values: dict[str, object] = {}
    source_priorities: dict[str, int] = {}
    sources = {name: "default" for name in names}

    should_discover = env is None or ENV_PREFIX + "CONFIG" in discovery_env
    if config_file is None and discover_config and should_discover:
        config_file = _discover_config_file(discovery_env)
    if config_file is not None:
        try:
            data = tomllib.loads(Path(config_file).read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(
                f"Could not parse config file {config_file}: {exc}",
                hint="The file must be valid TOML; see local-flow.example.toml.",
            ) from exc
        unknown = sorted(set(data) - set(names))
        if unknown:
            raise ConfigError(
                f"Unknown keys in {config_file}: {', '.join(unknown)}",
                hint=f"Valid keys: {', '.join(names)}",
            )
        for key, raw in data.items():
            values[key] = _coerce(key, raw, field_types.get(key, str))
            source_priorities[key] = 1
            sources[key] = "toml"

    for priority, env_layer in env_layers:
        source_name = "dotenv" if priority == 2 else "environment"
        for name in names:
            raw = env_layer.get(ENV_PREFIX + name.upper())
            if raw is not None and raw != "":
                values[name] = _coerce(name, raw, field_types.get(name, str))
                source_priorities[name] = priority
                sources[name] = source_name

    config = Config(**values)  # type: ignore[arg-type]
    profile_source = sources["asr_profile"]
    profile_priority = source_priorities.get("asr_profile", 0)
    backend_priority = source_priorities.get("asr_backend", 0)
    model_priority = source_priorities.get("asr_model", 0)
    config = resolve_asr_profile(
        config,
        profile_priority=profile_priority,
        backend_priority=backend_priority,
        model_priority=model_priority,
    )
    if config.asr_profile in ASR_PROFILE_MODELS:
        if profile_priority >= backend_priority:
            sources["asr_backend"] = f"profile:{profile_source}"
        if profile_priority >= model_priority:
            sources["asr_model"] = f"profile:{profile_source}"

    if config.mode not in VALID_MODES:
        raise ConfigError(
            f"Invalid mode: {config.mode!r}",
            hint=f"Valid values: {', '.join(VALID_MODES)}.",
        )

    if config.vad_backend not in VALID_VAD_BACKENDS:
        raise ConfigError(
            f"Invalid vad_backend: {config.vad_backend!r}",
            hint=f"Valid values: {', '.join(VALID_VAD_BACKENDS)}.",
        )

    if config.asr_backend not in VALID_ASR_BACKENDS:
        raise ConfigError(
            f"Invalid asr_backend: {config.asr_backend!r}",
            hint=f"Valid values: {', '.join(VALID_ASR_BACKENDS)}.",
        )

    if config.asr_profile not in VALID_ASR_PROFILES:
        raise ConfigError(
            f"Invalid asr_profile: {config.asr_profile!r}",
            hint=f"Valid values: {', '.join(VALID_ASR_PROFILES)}.",
        )

    # Whisper language codes are 2-3 lowercase ASCII letters (ISO 639-1 plus
    # a few 639-3 codes like "yue"/"haw"); "auto" means detect per utterance.
    lang = config.asr_language
    if config.asr_backend == "apple-dictation" and lang == "auto":
        raise ConfigError("Choose a specific language for Apple Dictation.")
    apple_region = (
        config.asr_backend == "apple-dictation" and len(lang) in (5, 6)
        and lang[-3] == "-" and lang[:-3].isalpha() and lang[-2:].isalpha() and lang.isascii()
    )
    if not apple_region and lang != "auto" and not (
        2 <= len(lang) <= 3 and lang.isascii() and lang.isalpha() and lang.islower()
    ):
        raise ConfigError(
            f"Invalid asr_language: {lang!r}",
            hint='Valid values: "auto" (detect per utterance) or a lowercase '
            'ISO 639 language code of 2-3 letters, e.g. "en", "fr".',
        )

    if config.history_retention not in VALID_HISTORY_RETENTIONS:
        raise ConfigError(
            f"Invalid history_retention: {config.history_retention!r}",
            hint=f"Valid values: {', '.join(VALID_HISTORY_RETENTIONS)}.",
        )

    if config.streaming not in VALID_STREAMING_MODES:
        raise ConfigError(
            f"Invalid streaming: {config.streaming!r}",
            hint=f"Valid values: {', '.join(VALID_STREAMING_MODES)}.",
        )

    if not 0 <= config.live_polish_timeout <= 120:
        raise ConfigError("Use 0 to 120 seconds for live_polish_timeout.")
    if len(config.translation_target) > 64 or any(
        not (ch.isalpha() or ch in " -()") for ch in config.translation_target
    ):
        raise ConfigError("Enter a language name or code for translation_target.")

    if config.cleanup_level not in VALID_CLEANUP_LEVELS:
        raise ConfigError(
            f"Invalid cleanup_level: {config.cleanup_level!r}",
            hint=f"Valid values: {', '.join(VALID_CLEANUP_LEVELS)}.",
        )

    if config.polish_backend not in VALID_POLISH_BACKENDS:
        raise ConfigError(
            f"Invalid polish_backend: {config.polish_backend!r}",
            hint=f"Valid values: {', '.join(VALID_POLISH_BACKENDS)}.",
        )

    if config.polish_backend == "auto":
        from local_flow.polish.s1_mini import is_s1_mini

        for field_name in ("normalizer_model", "rewrite_model"):
            model = getattr(config, field_name)
            if not model.strip() or model != model.strip() or not model.isprintable():
                raise ConfigError(f"Enter an explicit LM Studio model ID for {field_name}.")
        if is_s1_mini(config.rewrite_model):
            raise ConfigError("Choose a general-purpose rewrite_model. S1-mini only cleans text.")
        if config.rewrite_model.casefold() == config.normalizer_model.casefold():
            raise ConfigError("Choose different models for automatic routing or use lmstudio.")

    if config.vad_preset not in VALID_VAD_PRESETS:
        raise ConfigError(
            f"Invalid vad_preset: {config.vad_preset!r}",
            hint=f"Valid values: {', '.join(VALID_VAD_PRESETS)}.",
        )

    if config.pill_style not in VALID_PILL_STYLES:
        raise ConfigError(
            f"Invalid pill_style: {config.pill_style!r}",
            hint=f"Valid values: {', '.join(VALID_PILL_STYLES)}.",
        )

    if config.pill_position not in VALID_PILL_POSITIONS:
        raise ConfigError(
            f"Invalid pill_position: {config.pill_position!r}",
            hint=f"Valid values: {', '.join(VALID_PILL_POSITIONS)}.",
        )

    _mouse_hint = (
        "Only non-primary mouse buttons are supported: "
        f"{', '.join(b for b in VALID_MOUSE_BUTTONS if b)} "
        "(left/right are reserved for normal clicking); leave empty to disable."
    )
    if config.mouse_button not in VALID_MOUSE_BUTTONS:
        raise ConfigError(
            f"Invalid mouse_button: {config.mouse_button!r}", hint=_mouse_hint
        )

    if config.mouse_mode not in VALID_MOUSE_MODES:
        raise ConfigError(
            f"Invalid mouse_mode: {config.mouse_mode!r}",
            hint=f"Valid values: {', '.join(VALID_MOUSE_MODES)}.",
        )

    if config.mouse_enter_button not in VALID_MOUSE_BUTTONS:
        raise ConfigError(
            f"Invalid mouse_enter_button: {config.mouse_enter_button!r}", hint=_mouse_hint
        )

    if config.mouse_button and config.mouse_button == config.mouse_enter_button:
        raise ConfigError(
            f"mouse_button and mouse_enter_button cannot both be "
            f"{config.mouse_button!r}.",
            hint="Use a different button for each, or leave one of them empty.",
        )

    # Every configured keyboard hotkey (the main hotkey, cancel_hotkey,
    # transform_hotkey, command_hotkey, scratchpad_hotkey) must be distinct,
    # case-insensitively -- two listeners bound to the same key would race
    # for the same physical keypress with no defined winner. Checked
    # pairwise. cancel_hotkey has no "disabled" state (unlike the optional
    # trio below) so it always participates; transform_hotkey/command_hotkey/
    # scratchpad_hotkey are skipped when empty (disabled), so leaving them
    # unset (the default) never trips this. Mouse buttons (mouse_button/
    # mouse_enter_button) are a separate input device/namespace --
    # "middle"/"x1"/"x2" -- and are validated on their own above; they
    # can never collide with a keyboard key name, so they are not part of
    # this check.
    seen_hotkeys: dict[str, str] = {}
    for field_name, value in (
        ("hotkey", config.hotkey),
        ("cancel_hotkey", config.cancel_hotkey),
        ("transform_hotkey", config.transform_hotkey),
        ("command_hotkey", config.command_hotkey),
        ("scratchpad_hotkey", config.scratchpad_hotkey),
    ):
        if not value:
            continue
        key = value.lower()
        if key in seen_hotkeys:
            raise ConfigError(
                f"{field_name} and {seen_hotkeys[key]} cannot both be {value!r}.",
                hint="hotkey, cancel_hotkey, transform_hotkey, command_hotkey, "
                "and scratchpad_hotkey must all be distinct; leave "
                "transform_hotkey/command_hotkey/scratchpad_hotkey empty to "
                "disable that feature (cancel_hotkey has no disabled state, "
                "so it must be reassigned instead).",
            )
        seen_hotkeys[key] = field_name

    return ConfigSnapshot(
        config=config,
        config_path=Path(config_file) if config_file else None,
        sources=sources,
    )


def load_config(
    config_file: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Config:
    """Backward-compatible effective-config loader."""
    return load_config_snapshot(config_file=config_file, env=env).config
