"""Customer Support Agent (ADR-021, agent 1).

Answers questions about plans, coverage, exclusions and claim procedures:
- the answer comes from the existing knowledge-base RAG (assistant-service): grounded in uploaded documents, with page
  citations, and a "could not find" answer when the documents do not cover the question;
- when the question names two to four plans and asks to compare them, it adds a side-by-side table built only from the
  approved product catalogue (product-service);
- the user's own token is used for every call, so personal data is only what that user may already see;
- if assistant-service is down, it says so plainly instead of guessing (no answer from the model's own knowledge).
"""

import logging
import uuid
from typing import Any

from insureflow_common.errors import AppError

from ..tools.assistant import AssistantTool
from ..tools.http import StepLog, ToolUnavailableError
from ..tools.product import COMPARE_WORDS, ProductTool
from .base import AgentResult, Source

log = logging.getLogger("agent.support")

NAME = "customer_support"
UNAVAILABLE = (
    "The insurance knowledge assistant is temporarily unavailable, so I can't give you a verified answer right now. "
    "Please try again in a few minutes, or check your policy documents under Policies."
)
NOT_VERIFIED_NOTE = "This could not be verified in the InsureFlow documents."
COMPARISON_INTRO = "Here is a side-by-side comparison from the approved plan catalogue."
COMPARE_HINT = "To compare plans, name at least two of our plans:"


class CustomerSupportAgent:
    name = NAME

    def __init__(self, assistant: AssistantTool, products: ProductTool) -> None:
        self.assistant = assistant
        self.products = products

    def run(self, token: str, question: str, assistant_conversation_id: uuid.UUID | None, steps: StepLog) -> AgentResult:
        comparison, hint = self._comparison(token, question, steps)
        sources: list[Source] = [Source("product", f"Plan catalogue: {row['name']}", plan_code=row["code"]) for row in comparison]
        data: dict[str, Any] = {"planComparison": comparison} if comparison else {}

        try:
            rag = self.assistant.chat(token, question, assistant_conversation_id, steps)
        except ToolUnavailableError:
            if comparison:  # catalogue data is still verified and useful on its own
                return AgentResult(NAME, f"{COMPARISON_INTRO} {UNAVAILABLE}", True, sources, data, degraded=True)
            return AgentResult(NAME, UNAVAILABLE, False, [], {}, degraded=True)

        sources = [
            Source("document", s.document_name, document_id=s.document_id, page=s.page, plan_code=s.plan_code) for s in rag.sources
        ] + sources
        answer = rag.answer
        if comparison:
            # The table is the answer. A quoted passage (no language model configured) would only add noise.
            answer = f"{answer}\n\n{COMPARISON_INTRO}" if rag.grounded and rag.provider != "extractive" else COMPARISON_INTRO
        elif hint:
            answer = f"{answer}\n\n{hint}"
        verified = rag.grounded or bool(comparison)
        if not verified:
            answer = f"{answer}\n\n{NOT_VERIFIED_NOTE}" if NOT_VERIFIED_NOTE not in answer else answer
        return AgentResult(
            NAME,
            answer,
            verified,
            sources,
            data,
            state={"assistant_conversation_id": str(rag.conversation_id), "provider": rag.provider},
        )

    def _comparison(self, token: str, question: str, steps: StepLog) -> tuple[list[dict[str, Any]], str | None]:
        """(comparison rows, hint). The hint names the available plans when a comparison was asked for but fewer than
        two plans were recognised."""
        if not COMPARE_WORDS.search(question):
            return [], None
        try:
            plans = self.products.active_plans(token, steps)
            named = self.products.mentioned(question, plans)
            if len(named) < 2:
                names = ", ".join(p.name for p in plans)
                return [], (f"{COMPARE_HINT} {names}." if names else None)
            return self.products.compare(token, named, steps), None
        except (ToolUnavailableError, AppError) as exc:  # a comparison is extra; never fail the whole answer for it
            log.warning("plan comparison skipped: %s", exc)
            return [], None
