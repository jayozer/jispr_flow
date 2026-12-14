"""One live utterance, from release or end of speech to delivery."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from local_flow.config import Config
from local_flow.context.profiles import AppProfiles, speech_hints
from local_flow.context.router import ResolvedContext
from local_flow.insertion.recall import Focus, focused_field

if TYPE_CHECKING:
    from local_flow.pipeline import DictationPipeline


@dataclass
class LiveUtterance:
    config: Config
    pipeline: DictationPipeline
    stop: threading.Event | None
    released: float
    local_sink: bool = False
    focus: Focus = field(default_factory=Focus)
    ctx: ResolvedContext | None = None
    marks: dict[str, float] = field(default_factory=dict)
    _checked: bool = False

    def __post_init__(self) -> None:
        # Snapshot before queuing slow ASR. No accessibility lookup for a pad
        # or a headless pipeline. Dispatching keystrokes uses the same guard.
        if self.local_sink or self.pipeline.frontmost is None:
            return
        info = self.pipeline.frontmost.current()
        if self.pipeline.router:
            self.ctx = self.pipeline.router.resolve_for(info)
        else:
            self.ctx = ResolvedContext(app_id=info.app_id, app_name=info.title)
        if self.config.insert_method != "clipboard" or self.ctx.sink is not None:
            self.focus = focused_field()

    def can_insert(self) -> bool:
        if self.stop is not None and self.stop.is_set():
            return False
        if self.ctx is None:
            return True
        if self.ctx.app_id and self.pipeline.frontmost.current().app_id != self.ctx.app_id:
            return False
        if self.focus.element is not None or self.focus.secure:
            # Pasting moves the cursor. Subsequent checks for an explicitly
            # spoken key should verify the field but allow the new caret.
            expected = Focus(self.focus.element) if self._checked else self.focus
            self._checked = True
            return expected.matches(focused_field())
        return True

    def mark(self, stage: str) -> None:
        self.marks[stage] = time.monotonic()

    def process(self, pcm: bytes, rate: int, **kwargs):
        ctx = self.ctx
        if ctx and self.config.context_styles:
            ctx = AppProfiles(self.config.data_dir).apply(ctx, self.pipeline.corrections)
        token = speech_hints.set(ctx.vocabulary if ctx else ())
        try:
            self.mark("start")
            return self.pipeline.process_audio(
                pcm, rate, ctx=ctx, can_insert=self.can_insert, on_stage=self.mark, **kwargs
            )
        finally:
            speech_hints.reset(token)

    def timing(self) -> dict[str, float]:
        previous = self.marks["start"]
        values = {"queue_ms": round((previous - self.released) * 1000, 2)}
        for stage in ("recognition", "polish", "insertion"):
            current = self.marks.get(stage, previous)
            values[f"{stage}_ms"] = round((current - previous) * 1000, 2)
            previous = current
        values["total_ms"] = round((previous - self.released) * 1000, 2)
        return values


def warm_model(transcriber) -> None:
    """Preparation failure must leave the normal inference/retry path available."""
    prepare = getattr(transcriber, "prepare_live", None)
    if prepare is not None:
        try:
            prepare()
        except Exception:
            pass
