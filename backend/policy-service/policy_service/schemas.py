import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import Field

from insureflow_common.schemas import ApiModel


class MemberDetail(ApiModel):
    full_name: str = Field(min_length=2, max_length=150)
    relationship: str = Field(pattern="^(SELF|SPOUSE|SON|DAUGHTER|FATHER|MOTHER)$")
    date_of_birth: date
    gender: str = Field(pattern="^(MALE|FEMALE|OTHER)$")
    height_cm: int | None = Field(None, ge=30, le=250)
    weight_kg: int | None = Field(None, ge=2, le=300)
    smoker: bool = False
    pre_existing: bool = False
    medical_history: str | None = Field(None, max_length=1000, description="Declared conditions (sensitive)")


class NomineeIn(ApiModel):
    full_name: str = Field(min_length=2, max_length=150)
    relationship: str = Field(pattern="^(SPOUSE|SON|DAUGHTER|FATHER|MOTHER|BROTHER|SISTER|OTHER)$")
    phone: str | None = Field(None, pattern=r"^\+?[0-9]{10,15}$")


class ApplicationCreate(ApiModel):
    quote_id: uuid.UUID
    members: list[MemberDetail] = Field(min_length=1, max_length=10)
    nominee: NomineeIn | None = None
    document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)


class ApplicationUpdate(ApiModel):
    members: list[MemberDetail] = Field(min_length=1, max_length=10)
    nominee: NomineeIn | None = None
    document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)


class SubmitRequest(ApiModel):
    declarations_accepted: bool


class AssignRequest(ApiModel):
    underwriter_id: uuid.UUID | None = None


class InfoRequestIn(ApiModel):
    message: str = Field(min_length=5, max_length=2000)


class InfoResponseIn(ApiModel):
    response: str = Field(min_length=2, max_length=2000)
    document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)


class DecisionIn(ApiModel):
    decision: str = Field(pattern="^(APPROVE|REJECT)$")
    reason: str | None = Field(None, max_length=2000)


class InfoRequestOut(ApiModel):
    id: uuid.UUID
    message: str
    response: str | None
    document_ids: list[str]
    status: str
    created_at: datetime
    answered_at: datetime | None


class TimelineOut(ApiModel):
    action: str
    from_status: str | None
    to_status: str | None
    note: str | None
    actor_role: str | None
    at: datetime


class ApplicationOut(ApiModel):
    id: uuid.UUID
    application_no: str
    customer_id: uuid.UUID
    quote_id: uuid.UUID
    plan_id: uuid.UUID
    plan_name: str
    plan_type: str
    sum_insured: int
    premium_total: Decimal
    quote_snapshot: dict[str, Any]
    proposer: dict[str, Any]
    members: list[dict[str, Any]]
    nominee: dict[str, Any] | None
    document_ids: list[str]
    declarations_accepted: bool
    status: str
    assigned_underwriter_id: uuid.UUID | None
    decision_reason: str | None
    decided_at: datetime | None
    approval_expires_at: datetime | None
    submitted_at: datetime | None
    policy_id: uuid.UUID | None
    created_at: datetime
    info_requests: list[InfoRequestOut]
    timeline: list[TimelineOut]


class ApplicationSummary(ApiModel):
    id: uuid.UUID
    application_no: str
    customer_id: uuid.UUID
    plan_name: str
    sum_insured: int
    premium_total: Decimal
    status: str
    assigned_underwriter_id: uuid.UUID | None
    proposer: dict[str, Any]
    submitted_at: datetime | None
    created_at: datetime


class TermOut(ApiModel):
    term_no: int
    start_date: date | None
    end_date: date | None
    premium_total: Decimal
    payment_id: uuid.UUID


class HistoryOut(ApiModel):
    action: str
    details: dict[str, Any]
    actor_role: str | None
    at: datetime


class PolicyOut(ApiModel):
    id: uuid.UUID
    policy_no: str
    application_id: uuid.UUID
    customer_id: uuid.UUID
    plan_id: uuid.UUID
    plan_name: str
    plan_type: str
    line: str
    sum_insured: int
    remaining_sum_insured: Decimal
    claims_approved_total: Decimal
    proposer: dict[str, Any]
    members: list[dict[str, Any]]
    nominee: dict[str, Any] | None
    status: str
    start_date: date | None
    end_date: date | None
    current_term_no: int
    activated_at: datetime | None
    cancelled_at: datetime | None
    renewal_open: bool
    pending_renewal_id: uuid.UUID | None
    terms: list[TermOut]
    cancellation: dict[str, Any] | None
    created_at: datetime


class RenewRequest(ApiModel):
    quote_id: uuid.UUID


class RenewalOut(ApiModel):
    id: uuid.UUID
    policy_id: uuid.UUID
    quote_id: uuid.UUID
    premium_total: Decimal
    status: str
    expires_at: datetime


class CancellationIn(ApiModel):
    reason: str = Field(min_length=5, max_length=1000)


class CancellationDecisionIn(ApiModel):
    approve: bool
    note: str | None = Field(None, max_length=1000)


class PayableOut(ApiModel):
    amount: Decimal
    currency: str = "INR"
    customer_id: uuid.UUID
    description: str
