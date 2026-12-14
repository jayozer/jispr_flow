"""Explicit, exact-application writing overrides and speech hints."""

from __future__ import annotations

import json
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from local_flow.atomicio import atomic_write_text
from local_flow.config import VALID_CLEANUP_LEVELS
from local_flow.context.router import ResolvedContext
from local_flow.errors import ConfigError
from local_flow.personalization.corrections import CorrectionStore

# Keep queued dictations isolated. Never store a previous application's hints
# on the long-lived model. File transcription still uses the global dictionary.
speech_hints: ContextVar[tuple[str, ...]] = ContextVar("speech_hints", default=())


@dataclass(frozen=True)
class AppProfile:
    app_id: str
    cleanup_level: str = ""
    style: str = ""
    vocabulary: tuple[str, ...] = ()

    @classmethod
    def parse(cls, item: dict) -> AppProfile:
        if not isinstance(item, dict):
            raise ConfigError("Invalid app profile.")
        app_id = item.get("app_id")
        level = item.get("cleanup_level", "")
        style = item.get("style", "")
        terms = item.get("vocabulary", [])
        if not isinstance(app_id, str) or not app_id.strip() or len(app_id) > 255:
            raise ConfigError("Enter the application bundle identifier.")
        if level not in ("", *VALID_CLEANUP_LEVELS) or not isinstance(style, str):
            raise ConfigError("Choose a valid cleanup level and style.")
        if (
            not isinstance(terms, list)
            or len(terms) > 100
            or not all(
                isinstance(t, str) and t.strip() and len(t) <= 100 and t.isprintable()
                for t in terms
            )
        ):
            raise ConfigError("Use up to 100 words or phrases of at most 100 characters each.")
        return cls(
            app_id.strip(), level, style.strip(), tuple(dict.fromkeys(t.strip() for t in terms))
        )


class AppProfiles:
    """Separate from legacy substring matches in app_styles.json."""

    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / "app_profiles.json"

    def load(self) -> list[AppProfile]:
        try:
            items = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (ValueError, OSError) as exc:
            raise ConfigError("Unable to read app_profiles.json.") from exc
        if not isinstance(items, list):
            raise ConfigError("Expected a list in app_profiles.json.")
        return [AppProfile.parse(item) for item in items]

    def update(self, app_id: str, profile: AppProfile | None) -> None:
        entries = [asdict(p) for p in self.load() if p.app_id != app_id]
        if profile is not None:
            entries.append(asdict(profile))
        atomic_write_text(self.path, json.dumps(entries, ensure_ascii=False, indent=2) + "\n")

    def apply(self, ctx: ResolvedContext, corrections: CorrectionStore | None) -> ResolvedContext:
        if not ctx.app_id:
            return ctx
        try:
            profile = next((p for p in self.load() if p.app_id == ctx.app_id), None)
        except ConfigError:
            profile = None  # A broken optional file must not block dictation.
        try:
            rules = corrections.list_rules() if corrections else []
        except (ConfigError, OSError):
            rules = []
        approved = [rule.replacement for rule in reversed(rules) if rule.app_id == ctx.app_id]
        if profile:
            ctx = replace(
                ctx, cleanup_level=profile.cleanup_level or None, style=profile.style or ctx.style
            )
            approved = [*profile.vocabulary, *approved]
        # Leave space for the starred global dictionary in the bounded ASR prompt.
        terms: dict[str, None] = {}
        remaining = 500
        for term in approved:
            if term in terms or len(term) + 2 > remaining:
                continue
            terms[term] = None
            remaining -= len(term) + 2
            if len(terms) >= 32:
                break
        return replace(ctx, vocabulary=tuple(terms))
