"""Versioned event contracts, envelope, outbox recording and idempotent processing."""

import logging
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .context import correlation_id_var, get_correlation_id
from .db import Database, utcnow
from .security import Principal

log = logging.getLogger("insureflow.events")

EXCHANGE = "insureflow.events"

# event type -> (routing key base, audited entity type, payload field holding the entity id)
EVENT_CATALOG: dict[str, tuple[str, str, str]] = {
    "CustomerRegistered": ("auth.customer.registered", "user", "user_id"),
    "EmailVerificationRequested": ("auth.email.verification_requested", "user", "user_id"),
    "PasswordResetRequested": ("auth.password.reset_requested", "user", "user_id"),
    "PasswordChanged": ("auth.password.changed", "user", "user_id"),
    "UserLoggedIn": ("auth.user.logged_in", "user", "user_id"),
    "UserLoginFailed": ("auth.user.login_failed", "user", "user_id"),
    "UserActivated": ("auth.user.activated", "user", "user_id"),
    "UserDeactivated": ("auth.user.deactivated", "user", "user_id"),
    "UserRolesChanged": ("auth.user.roles_changed", "user", "user_id"),
    "StaffUserCreated": ("auth.staff.created", "user", "user_id"),
    "CustomerProfileUpdated": ("customer.profile.updated", "customer", "customer_id"),
    "KycSubmitted": ("customer.kyc.submitted", "customer", "customer_id"),
    "KycVerified": ("customer.kyc.verified", "customer", "customer_id"),
    "KycRejected": ("customer.kyc.rejected", "customer", "customer_id"),
    "KycResubmissionRequested": ("customer.kyc.resubmission_requested", "customer", "customer_id"),
    "KycCheckCompleted": ("customer.kyc.check_completed", "customer", "customer_id"),
    "ProductPublished": ("product.plan.published", "plan", "plan_id"),
    "ProductDeactivated": ("product.plan.deactivated", "plan", "plan_id"),
    "RatingTablePublished": ("product.rating.published", "plan", "plan_id"),
    "QuoteGenerated": ("quotation.quote.generated", "quote", "quote_id"),
    "ApplicationSubmitted": ("policy.application.submitted", "application", "application_id"),
    "ApplicationAssigned": ("policy.application.assigned", "application", "application_id"),
    "AdditionalInformationRequested": ("policy.application.info_requested", "application", "application_id"),
    "ApplicationInfoProvided": ("policy.application.info_provided", "application", "application_id"),
    "ApplicationApproved": ("policy.application.approved", "application", "application_id"),
    "ApplicationRejected": ("policy.application.rejected", "application", "application_id"),
    "ApplicationWithdrawn": ("policy.application.withdrawn", "application", "application_id"),
    "PolicyCreated": ("policy.policy.created", "policy", "policy_id"),
    "PolicyActivated": ("policy.policy.activated", "policy", "policy_id"),
    "PolicyActivationBlocked": ("policy.policy.activation_blocked", "policy", "policy_id"),
    "PolicyCreationFailed": ("policy.policy.creation_failed", "application", "application_id"),
    "PolicyRenewalDue": ("policy.policy.renewal_due", "policy", "policy_id"),
    "PolicyRenewed": ("policy.policy.renewed", "policy", "policy_id"),
    "PolicyCancellationRequested": ("policy.policy.cancellation_requested", "policy", "policy_id"),
    "PolicyCancellationRejected": ("policy.policy.cancellation_rejected", "policy", "policy_id"),
    "PolicyCancelled": ("policy.policy.cancelled", "policy", "policy_id"),
    "PolicyExpired": ("policy.policy.expired", "policy", "policy_id"),
    "PaymentInitiated": ("payment.payment.initiated", "payment", "payment_id"),
    "PaymentSucceeded": ("payment.payment.succeeded", "payment", "payment_id"),
    "PaymentFailed": ("payment.payment.failed", "payment", "payment_id"),
    "RefundProcessed": ("payment.refund.processed", "payment", "payment_id"),
    "ClaimSubmitted": ("claims.claim.submitted", "claim", "claim_id"),
    "ClaimAssigned": ("claims.claim.assigned", "claim", "claim_id"),
    "ClaimInfoRequested": ("claims.claim.info_requested", "claim", "claim_id"),
    "ClaimInfoProvided": ("claims.claim.info_provided", "claim", "claim_id"),
    "ClaimApproved": ("claims.claim.approved", "claim", "claim_id"),
    "ClaimRejected": ("claims.claim.rejected", "claim", "claim_id"),
    "ClaimSettlementInitiated": ("claims.claim.settlement_initiated", "claim", "claim_id"),
    "ClaimSettled": ("claims.claim.settled", "claim", "claim_id"),
    "ClaimAssessmentCompleted": ("claims.claim.assessment_completed", "claim", "claim_id"),
    "DocumentUploaded": ("document.document.uploaded", "document", "document_id"),
    "DocumentVerified": ("document.document.verified", "document", "document_id"),
    "DocumentRejected": ("document.document.rejected", "document", "document_id"),
    "PolicyDocumentGenerated": ("document.policy_document.generated", "document", "document_id"),
    # AI agents (ADR-021): automated document check finished (status and type only; no extracted personal data)
    "DocumentAiVerificationCompleted": ("agent.document_verification.completed", "document", "document_id"),
    # AI agents (ADR-021): claim analysis for an officer finished (next-step suggestion only; never a decision)
    "ClaimAiAnalysisCompleted": ("agent.claim_analysis.completed", "claim", "claim_id"),
    # assistant-service knowledge base (ADR-017). Payloads carry metadata only, never document text or chat content.
    "KnowledgeDocumentUploaded": ("assistant.knowledge_document.uploaded", "knowledge_document", "document_id"),
    "KnowledgeDocumentUpdated": ("assistant.knowledge_document.updated", "knowledge_document", "document_id"),
    "KnowledgeDocumentIndexed": ("assistant.knowledge_document.indexed", "knowledge_document", "document_id"),
    "KnowledgeDocumentIndexingFailed": ("assistant.knowledge_document.indexing_failed", "knowledge_document", "document_id"),
    "KnowledgeDocumentDeleted": ("assistant.knowledge_document.deleted", "knowledge_document", "document_id"),
}


def routing_key_for(event_type: str, version: int = 1) -> str:
    if event_type not in EVENT_CATALOG:
        raise KeyError(f"Unknown event type {event_type!r}; add it to EVENT_CATALOG")
    return f"{EVENT_CATALOG[event_type][0]}.v{version}"


class Actor(BaseModel):
    user_id: str | None = None
    role: str | None = None


class EventEnvelope(BaseModel):
    event_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    event_type: str
    event_version: int = 1
    occurred_at: datetime = Field(default_factory=utcnow)
    producer: str
    correlation_id: str | None = None
    causation_id: uuid.UUID | None = None
    actor: Actor = Field(default_factory=Actor)
    payload: dict[str, Any]

    @property
    def routing_key(self) -> str:
        return routing_key_for(self.event_type, self.event_version)


def record_event(
    session: Session,
    outbox_model: Any,
    *,
    producer: str,
    event_type: str,
    payload: dict[str, Any],
    actor: Principal | None = None,
    causation: "EventEnvelope | None" = None,
    version: int = 1,
) -> EventEnvelope:
    """Write an event to the service's outbox in the caller's transaction (transactional outbox pattern)."""
    env = EventEnvelope(
        event_type=event_type,
        event_version=version,
        producer=producer,
        correlation_id=get_correlation_id() or (causation.correlation_id if causation else None),
        causation_id=causation.event_id if causation else None,
        actor=Actor(user_id=str(actor.sub), role=actor.primary_role) if actor else (causation.actor if causation else Actor()),
        payload=payload,
    )
    data = env.model_dump(mode="json")
    session.add(outbox_model(id=env.event_id, event_type=event_type, routing_key=env.routing_key, envelope=data))
    return env


Handler = Callable[[Session, EventEnvelope], None]


class EventHandlers:
    """Registry of event handlers for one consuming service."""

    def __init__(self) -> None:
        self._handlers: dict[str, Handler] = {}
        self.catch_all: Handler | None = None

    def on(self, *event_types: str) -> Callable[[Handler], Handler]:
        def deco(fn: Handler) -> Handler:
            for et in event_types:
                routing_key_for(et)  # validate name
                self._handlers[et] = fn
            return fn

        return deco

    def on_any(self, fn: Handler) -> Handler:
        self.catch_all = fn
        return fn

    def get(self, event_type: str) -> Handler | None:
        return self._handlers.get(event_type) or self.catch_all

    @property
    def event_types(self) -> list[str]:
        return sorted(self._handlers)

    def binding_keys(self) -> list[str]:
        if self.catch_all is not None:
            return ["#"]
        return [f"{EVENT_CATALOG[et][0]}.*" for et in self.event_types]


def process_event(db: Database, processed_model: Any, handlers: EventHandlers, message: dict[str, Any]) -> bool:
    """Idempotently apply one event. The handler's writes and the inbox row commit together.

    Returns True if handled, False if skipped (duplicate or no handler). Exceptions propagate for retry.
    """
    env = EventEnvelope.model_validate(message)
    handler = handlers.get(env.event_type)
    if handler is None:
        return False
    token = correlation_id_var.set(env.correlation_id)
    try:
        with db.session() as session:
            if session.get(processed_model, env.event_id) is not None:
                log.info("Duplicate event %s (%s) ignored", env.event_id, env.event_type)
                return False
            handler(session, env)
            session.add(processed_model(event_id=env.event_id, event_type=env.event_type, processed_at=utcnow()))
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                log.info("Event %s processed concurrently; skipping", env.event_id)
                return False
        return True
    finally:
        correlation_id_var.reset(token)
