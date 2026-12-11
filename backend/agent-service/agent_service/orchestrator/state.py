"""Shared workflow state of the Supervisor (LangGraph) and the per-request context the nodes need.

`SupervisorState` is what flows between the graph nodes: the request, the routing decision, the targets that were
resolved, and the results / errors of every agent that ran. List fields use an "append" reducer, so each node only
returns what it adds.

`RunContext` holds things that are not workflow data and must never be serialised or shown: the database session,
the caller (Principal), the caller's own bearer token and the tool-call log. It is passed to `graph.invoke(context=...)`.
"""

import operator
import uuid
from dataclasses import dataclass, field
from typing import Annotated, Any, NotRequired, TypedDict

from sqlalchemy.orm import Session

from insureflow_common.errors import AppError
from insureflow_common.security import Principal

from ..agents.base import AgentResult
from ..tools.http import StepLog

# Agent names (node names in the graph)
SUPPORT = "customer_support"
DOCUMENTS = "document_verification"
CLAIMS = "claims_analysis"
AGENT_ORDER = (DOCUMENTS, CLAIMS, SUPPORT)  # documents are checked before a claim is analysed; questions last


class AgentError(TypedDict):
    agent: str
    code: str  # DEPENDENCY_UNAVAILABLE, NOT_FOUND, FORBIDDEN ...
    message: str  # safe to show to the user
    attempts: int
    exception: NotRequired[AppError]  # the original refusal (kept for the HTTP status; never serialised)


class SupervisorState(TypedDict, total=False):
    # request
    message: str
    document_id: str | None  # chosen in the portal, named in the message, or remembered from the conversation
    claim_id: str | None
    claim_ref: str | None  # a claim number typed in the message (CLM-...), resolved to claim_id by the "resolve" node
    # routing
    intents: list[str]  # agents still to run, in order
    routed_by: str  # rules | llm | default | context
    clarification: str | None  # set when a target is missing: the question to ask the user instead of guessing
    choices: list[dict[str, Any]]  # e.g. the user's recent documents to pick from
    notes: list[str]  # short user-facing notes added by the supervisor (e.g. why an agent was not used)
    # results (append-only)
    route: Annotated[list[str], operator.add]  # agents that ran, in order
    results: Annotated[list[AgentResult], operator.add]
    errors: Annotated[list[AgentError], operator.add]
    final: AgentResult  # set by the "combine" node


@dataclass
class RunContext:
    session: Session
    principal: Principal
    token: str  # the caller's own token: the called services decide what this user may see
    steps: StepLog
    assistant_conversation_id: uuid.UUID | None = None
    extra: dict[str, Any] = field(default_factory=dict)  # values a node passes to a later node (not shown)
