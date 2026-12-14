"""Choose a local writing model from the current request without a classifier call."""

from __future__ import annotations

from local_flow.errors import LMStudioModelError
from local_flow.llm.base import ChatClient, Message
from local_flow.polish.s1_mini import is_s1_mini

RULES_FALLBACK = "Rules · fallback"


def route_label(client: ChatClient) -> str:
    """Short display name for the model that actually returned accepted text."""
    model = getattr(client, "model", "")
    if not isinstance(model, str):
        return "LM Studio"
    if is_s1_mini(model):
        return "S1-mini"
    name = model.replace("\\", "/").rsplit("/", 1)[-1]
    if name.lower().startswith("qwen4"):
        return "Qwen4"
    return name or "LM Studio"


class AutomaticPolishClient(ChatClient):
    """Explicit commands always use the rewrite model. Dictation chooses per call.

    The selected client stays local to one request. Even a timed-out worker
    finishing later cannot change the choice for the next utterance.
    """

    def __init__(self, normalizer: ChatClient, rewrite: ChatClient) -> None:
        self.normalizer = normalizer
        self.rewrite = rewrite

    def select(
        self, *, language: str | None, style: str, level: str, custom_instructions: bool
    ) -> ChatClient:
        # Speech adapters currently expose the configured language. With
        # auto-detection the actual language of this utterance is unknown.
        language_code = (language or "auto").lower().split("-")[0]
        if (
            language_code not in {"en", "english"}
            or style == "email"
            or level == "high"
            or custom_instructions
        ):
            return self.rewrite
        return self.normalizer

    def chat(
        self,
        messages: list[Message],
        *,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> str:
        # Explicit commands and transforms replace a selection directly. A
        # chat-style answer with several alternatives would overwrite it.
        if messages and messages[0].get("role") == "system":
            instruction = (
                "Your response replaces text in an editor. Supply one ready-to-insert "
                "version without any introduction, explanation, or alternatives "
                "unless the instruction explicitly asks for them."
            )
            system = {**messages[0], "content": messages[0]["content"] + "\n" + instruction}
            messages = [system, *messages[1:]]
        return self.rewrite.chat(messages, temperature=temperature, max_tokens=max_tokens)

    def chat_stream(self, messages: list[Message], **options):
        stream = getattr(self.rewrite, "chat_stream", None)
        if stream is None:
            raise LMStudioModelError("The selected rewrite client cannot stream responses.")
        return stream(messages, **options)

    def close(self) -> None:
        try:
            if self.normalizer is not self.rewrite:
                close = getattr(self.normalizer, "close", None)
                if close is not None:
                    close()
        finally:
            close = getattr(self.rewrite, "close", None)
            if close is not None:
                close()
