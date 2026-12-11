"""The Supervisor's LangGraph workflow.

    START -> classify -> resolve -> [document_verification] -> [claims_analysis] -> [customer_support] -> combine -> END
                                     \\___________________ conditional edges: only the agents the request needs ___/

- classify: router.classify() (portal selection, keyword rules, optional LLM label, role gate).
- resolve:  turns a typed claim number into a claim id and asks the user which document / claim they mean when no
            target is known, instead of guessing. A claim analysis always runs the document check first.
- agent nodes: run one agent with the caller's own token; one retry when a service is unreachable; a refusal from a
            service (404 / 403 ...) is recorded as a safe message and the other agents still run.
- combine:  one answer for the user, with every agent's sources and structured data, the route taken and the notes.

No checkpointer: the graph is stateless; conversation state (the assistant thread, the last document / claim) is
stored in agent_db by the service layer.
"""

import logging
import uuid
from collections.abc import Callable
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from insureflow_common.errors import AppError
from insureflow_common.llm.base import ChatModel

from ..agents.base import AgentResult, Source
from ..agents.claims_analysis import ClaimsAnalysisAgent
from ..agents.document_verification import DocumentVerificationAgent, view_for
from ..agents.support import CustomerSupportAgent
from ..tools.http import ToolUnavailableError
from ..tools.records import RecordTools
from ..verification.service import CHECKED_CATEGORIES
from . import router
from .state import CLAIMS, DOCUMENTS, SUPPORT, AgentError, RunContext, SupervisorState

log = logging.getLogger("agent.supervisor")

COMBINE = "combine"
LABELS = {DOCUMENTS: "Document check", CLAIMS: "Claim analysis", SUPPORT: "Answer"}
UNAVAILABLE = {
    DOCUMENTS: "The document check is temporarily unavailable. Please try again shortly.",
    CLAIMS: "Claim analysis is temporarily unavailable. Please try again shortly.",
    SUPPORT: "The insurance knowledge assistant is temporarily unavailable. Please try again shortly.",
}
REFUSED = {
    DOCUMENTS: "I couldn't find that document in your account, or you don't have access to it.",
    CLAIMS: "I couldn't find that claim, or you don't have access to it.",
    SUPPORT: "The assistant could not answer this request.",
}
ASK_DOCUMENT = "Which document should I check? Pick one of your recent uploads below, or open it from Documents."
NO_DOCUMENTS = "I couldn't find any uploaded documents in your account yet. Upload one under Documents and ask again."
ASK_CLAIM = "Which claim should I analyse? Give the claim number (for example CLM-2026-000042) or select it in the AI Claims Assistant."
CLAIM_NOT_FOUND = "I couldn't find claim {ref}, or you don't have access to it."
MAX_CHOICES = 5
CLAIM_DOCUMENTS = 10


def build_workflow(
    support: CustomerSupportAgent,
    documents: DocumentVerificationAgent,
    claims: ClaimsAnalysisAgent,
    records: RecordTools,
    *,
    llm: ChatModel | None,
    retries: int = 1,
) -> CompiledStateGraph[Any, Any, Any, Any]:
    # ------------------------------------------------------------------ nodes

    def classify(state: SupervisorState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        ctx = runtime.context
        r = router.classify(
            ctx.principal,
            state["message"],
            document_id=state.get("document_id"),
            claim_id=state.get("claim_id"),
            last_document_id=ctx.extra.get("last_document_id"),
            last_claim_id=ctx.extra.get("last_claim_id"),
            llm=llm,
        )
        log.info("supervisor route: %s (by %s)", r.intents, r.routed_by)
        return {
            "intents": r.intents,
            "routed_by": r.routed_by,
            "document_id": r.document_id,
            "claim_id": r.claim_id,
            "claim_ref": r.claim_ref,
            "notes": r.notes,
        }

    def resolve(state: SupervisorState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        ctx = runtime.context
        intents = list(state["intents"])
        out: dict[str, Any] = {}
        if CLAIMS in intents:
            claim_id = state.get("claim_id")
            ref = state.get("claim_ref")
            if not claim_id and ref:
                try:
                    hits = records.find_claims(ctx.token, ref, 5, ctx.steps)
                except ToolUnavailableError:
                    return {"intents": [i for i in intents if i != CLAIMS], "errors": [_error(CLAIMS, "DEPENDENCY_UNAVAILABLE", 1)]}
                match = next((c for c in hits if str(c.get("claimNo", "")).upper() == ref), None)
                if match is None:
                    return {
                        "intents": [i for i in intents if i not in (CLAIMS, DOCUMENTS)],
                        "clarification": CLAIM_NOT_FOUND.format(ref=ref),
                    }
                claim_id = str(match["id"])
            if not claim_id:
                return {"intents": [i for i in intents if i not in (CLAIMS, DOCUMENTS)], "clarification": ASK_CLAIM}
            out["claim_id"] = claim_id
            if DOCUMENTS not in intents:  # the claim's documents are checked first and passed on
                intents.insert(0, DOCUMENTS)
        elif DOCUMENTS in intents and not state.get("document_id"):
            intents.remove(DOCUMENTS)
            try:
                docs = records.recent_documents(ctx.token, MAX_CHOICES, ctx.steps)
            except ToolUnavailableError:
                return {"intents": intents, "errors": [_error(DOCUMENTS, "DEPENDENCY_UNAVAILABLE", 1)]}
            choices = [
                {
                    "documentId": d["id"],
                    "fileName": d.get("originalFilename"),
                    "category": d.get("category"),
                    "uploadedAt": d.get("createdAt"),
                }
                for d in docs
            ]
            out["choices"] = choices
            out["clarification"] = ASK_DOCUMENT if choices else NO_DOCUMENTS
        out["intents"] = intents
        return out

    def run_documents(state: SupervisorState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        ctx = runtime.context
        if state.get("claim_id") and CLAIMS in state["intents"]:
            return _attempt(DOCUMENTS, lambda: _check_claim_documents(ctx, str(state["claim_id"])), retries)
        doc_id = str(state.get("document_id"))

        def once() -> AgentResult:
            result, _ = documents.run(ctx.session, ctx.token, ctx.principal, uuid.UUID(doc_id), ctx.steps)
            ctx.extra["last_document_id"] = doc_id
            return result

        return _attempt(DOCUMENTS, once, retries)

    def _check_claim_documents(ctx: RunContext, claim_id: str) -> AgentResult:
        docs = records.claim_documents(ctx.token, records.claim(ctx.token, claim_id, ctx.steps), CLAIM_DOCUMENTS, ctx.steps)
        rows, unread = [], []
        for d in docs:
            if str(d.get("category")) not in CHECKED_CATEGORIES:
                continue
            try:  # one unreadable file must not hide the others
                rows.append(
                    documents.verifier.verify(
                        ctx.session, ctx.token, ctx.principal, uuid.UUID(str(d["id"])), ctx.steps, with_workflow=False, claim_id=claim_id
                    )
                )
            except (ToolUnavailableError, AppError):
                unread.append(str(d.get("originalFilename") or d["id"]))
        # Handed to the Claims Analysis Agent. If some files could not be read it looks again itself (checked files come
        # from the cache), so the files it could not read are reported as such and not as missing.
        ctx.extra["prechecked"] = None if unread else [r.report for r in rows]
        review = sum(1 for r in rows if r.status != "no_issues_found")
        answer = (
            f"Checked {len(rows)} claim document(s); {review} need a closer look."
            if rows
            else ("None of the claim's documents could be read." if unread else "This claim has no documents to check yet.")
        )
        if unread:
            answer += f" {len(unread)} file(s) could not be read: {', '.join(unread[:5])}."
        return AgentResult(
            DOCUMENTS,
            answer,
            verified=True,
            sources=[Source("document", str(r.report.get("fileName") or "document"), document_id=str(r.document_id)) for r in rows],
            data={"verifications": [view_for(ctx.principal, r) for r in rows]},
        )

    def run_claims(state: SupervisorState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        ctx = runtime.context
        claim_id = str(state.get("claim_id"))

        def once() -> AgentResult:
            result, _ = claims.run(ctx.session, ctx.token, ctx.principal, uuid.UUID(claim_id), ctx.steps, ctx.extra.get("prechecked"))
            ctx.extra["last_claim_id"] = claim_id
            return result

        return _attempt(CLAIMS, once, retries)

    def run_support(state: SupervisorState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        ctx = runtime.context
        # The support agent has its own safe fallback when the knowledge assistant is down, so no retry here.
        message = state["message"]
        if DOCUMENTS in state.get("intents", []) or CLAIMS in state.get("intents", []):
            message = router.question_part(message)  # only the question goes to the knowledge base
        return _attempt(SUPPORT, lambda: support.run(ctx.token, message, ctx.assistant_conversation_id, ctx.steps), 0)

    def combine(state: SupervisorState) -> dict[str, Any]:
        return {"final": combine_results(dict(state))}

    # ------------------------------------------------------------------ edges

    def next_step(state: SupervisorState) -> str:
        done = set(state.get("route", [])) | {e["agent"] for e in state.get("errors", [])}
        for agent in state.get("intents", []):
            if agent not in done:
                return agent
        return COMBINE

    g = StateGraph(SupervisorState, context_schema=RunContext)
    g.add_node("classify", classify)
    g.add_node("resolve", resolve)
    g.add_node(DOCUMENTS, run_documents)
    g.add_node(CLAIMS, run_claims)
    g.add_node(SUPPORT, run_support)
    g.add_node(COMBINE, combine)
    g.add_edge(START, "classify")
    g.add_edge("classify", "resolve")
    targets = [DOCUMENTS, CLAIMS, SUPPORT, COMBINE]
    for node in ("resolve", DOCUMENTS, CLAIMS, SUPPORT):
        g.add_conditional_edges(node, next_step, targets)
    g.add_edge(COMBINE, END)
    return g.compile()


def _error(agent: str, code: str, attempts: int, message: str | None = None) -> AgentError:
    if message is None:
        message = UNAVAILABLE[agent] if code == "DEPENDENCY_UNAVAILABLE" else REFUSED[agent]
    return AgentError(agent=agent, code=code, message=message, attempts=attempts)


def _attempt(agent: str, fn: Callable[[], AgentResult], retries: int) -> dict[str, Any]:
    """Run one agent. Unreachable services are retried; refusals (AppError) are not, and keep the original error so
    a single-agent request can still return the right HTTP status."""
    attempts = 0
    while True:
        attempts += 1
        try:
            return {"route": [agent], "results": [fn()]}
        except ToolUnavailableError as exc:
            if attempts <= retries:
                log.warning("%s: %s unavailable, retrying (%s/%s)", agent, exc, attempts, retries)
                continue
            return {"errors": [_error(agent, "DEPENDENCY_UNAVAILABLE", attempts)]}
        except AppError as exc:
            err = _error(agent, exc.code, attempts)
            err["exception"] = exc  # used by the service layer for the HTTP status, never serialised
            return {"errors": [err]}


def combine_results(state: dict[str, Any]) -> AgentResult:
    """One reply from all agents that ran: answers in workflow order, merged sources and data, errors as safe text."""
    results: list[AgentResult] = state.get("results", [])
    errors: list[AgentError] = state.get("errors", [])
    parts: list[str] = []
    if state.get("clarification"):
        parts.append(str(state["clarification"]))
    multi = len(results) + len(errors) > 1
    for r in results:
        parts.append(f"**{LABELS[r.agent]}:** {r.answer}" if multi else r.answer)
    for e in errors:
        parts.append(f"**{LABELS[e['agent']]}:** {e['message']}" if multi else e["message"])
    parts.extend(state.get("notes") or [])

    sources: list[Source] = []
    seen: set[tuple[Any, ...]] = set()
    data: dict[str, Any] = {}
    for r in results:
        for src in r.sources:
            key = (src.kind, src.title, src.document_id, src.page, src.plan_code)
            if key not in seen:
                seen.add(key)
                sources.append(src)
        data.update(r.data)
    data["route"] = [r.agent for r in results]
    data["routedBy"] = state.get("routed_by", "default")
    if state.get("choices") is not None and state.get("clarification"):
        data["documentChoices"] = state["choices"]
    if errors:
        data["errors"] = [{"agent": e["agent"], "code": e["code"], "message": e["message"]} for e in errors]

    agent = results[0].agent if len(results) == 1 and not errors else "supervisor"
    support_state = next((r.state for r in results if r.agent == SUPPORT), {})
    return AgentResult(
        agent=agent,
        answer="\n\n".join(p for p in parts if p),
        verified=bool(results) and not errors and all(r.verified for r in results),
        sources=sources,
        data=data,
        degraded=any(r.degraded for r in results) or any(e["code"] == "DEPENDENCY_UNAVAILABLE" for e in errors),
        state=dict(support_state),
    )
