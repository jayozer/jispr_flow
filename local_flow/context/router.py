"""Resolve per-utterance style/sink/app_id from the frontmost app.

Consulted once per utterance (when recording stops), not per insert, so a
single ``resolve()`` call determines the style override, insertion sink, and
history ``app`` value for that dictation.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from dataclasses import dataclass

from local_flow.context.frontmost import FrontmostAppProvider
from local_flow.insertion.base import TextSink
from local_flow.personalization.store import AppRule, match_app_rule


@dataclass(frozen=True)
class ResolvedContext:
    """What ``DictationPipeline.process_transcript`` should use for this utterance."""

    app_id: str = ""
    style: str | None = None  # None -> polisher default
    sink: TextSink | None = None  # None -> pipeline default sink
    app_name: str = ""
    cleanup_level: str | None = None
    vocabulary: tuple[str, ...] = ()


class ContextRouter:
    """Maps the frontmost app to a style/sink override via ``AppRule`` matching."""

    def __init__(
        self,
        provider: FrontmostAppProvider,
        rules: dict[str, AppRule],
        sinks_by_method: Mapping[str, TextSink],
    ) -> None:
        self.provider = provider
        self.rules = rules
        self.sinks_by_method = sinks_by_method
        # A typo'd per-app "insert" (e.g. "Type" -- the lookup is
        # case-sensitive, like config.insert_method) would otherwise fall
        # back to the default sink silently on every utterance; warn once at
        # construction instead, naming the rule and the valid values.
        # resolve() still degrades to the default sink, unchanged.
        for rule_key, rule in rules.items():
            if rule.insert and rule.insert not in sinks_by_method:
                valid = ", ".join(sorted(sinks_by_method)) or "(none)"
                print(
                    f"warning: app_styles.json rule {rule_key!r}: unknown "
                    f"insert {rule.insert!r}; using the default sink "
                    f"(valid values: {valid})",
                    file=sys.stderr,
                )

    def resolve(self) -> ResolvedContext:
        return self.resolve_for(self.provider.current())

    def resolve_for(self, info) -> ResolvedContext:
        rule = match_app_rule(self.rules, info.app_id, info.title)
        if rule is None:
            return ResolvedContext(app_id=info.app_id, app_name=info.title)
        style = rule.style or None
        sink = self.sinks_by_method.get(rule.insert) if rule.insert else None
        return ResolvedContext(app_id=info.app_id, style=style, sink=sink, app_name=info.title)
