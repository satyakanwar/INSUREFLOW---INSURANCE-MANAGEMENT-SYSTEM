"""What every agent returns. The supervisor (Phase 5) combines these; the API turns them into responses."""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Source:
    """A reference the user can check: an uploaded document page, or the product catalogue."""

    kind: str  # "document" | "product"
    title: str
    document_id: str | None = None
    page: int | None = None
    plan_code: str | None = None


@dataclass
class AgentResult:
    agent: str
    answer: str
    verified: bool  # True only when the answer is grounded in retrieved documents or catalogue data
    sources: list[Source] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)  # structured output (comparison table, report ...)
    degraded: bool = False  # a dependency was down and a safe fallback answer was returned
    state: dict[str, Any] = field(default_factory=dict)  # values to remember for the next turn (not shown to the user)
