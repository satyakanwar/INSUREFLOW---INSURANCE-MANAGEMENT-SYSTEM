"""The two interfaces the RAG pipeline depends on."""

from dataclasses import dataclass
from typing import Protocol


@dataclass
class Completion:
    """Result of one chat call. `failed` means "no usable answer" (the caller falls back); `declined` means a safety block."""

    text: str
    provider: str
    declined: bool = False
    failed: bool = False
    input_tokens: int | None = None
    output_tokens: int | None = None


class ChatModel(Protocol):
    name: str

    def complete(self, system: str, messages: list[dict[str, str]]) -> Completion: ...


class EmbeddingError(Exception):
    """Embedding failed. The message is safe to show to staff."""


class LlmError(Exception):
    """Provider failure. The message is safe to log and to show to staff: no keys, no prompt text, no response bodies."""

    def __init__(self, message: str, *, status: int | None = None, transient: bool = False, detail: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.transient = transient
        self.detail = detail  # provider's error message; used only to adapt parameters, never logged
