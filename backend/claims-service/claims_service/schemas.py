import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import Field, model_validator

from insureflow_common.schemas import ApiModel


class ClaimCreate(ApiModel):
    policy_id: uuid.UUID
    member_id: str = Field(min_length=1, max_length=64)
    claim_type: str = Field(pattern="^(HOSPITALISATION|DAY_CARE|CRITICAL_ILLNESS|OTHER)$")
    incident_date: date
    admission_date: date | None = None
    discharge_date: date | None = None
    hospital_name: str = Field(min_length=2, max_length=200)
    diagnosis_summary: str = Field(min_length=5, max_length=2000)
    claimed_amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    document_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def dates(self) -> "ClaimCreate":
        if self.admission_date and self.discharge_date and self.discharge_date < self.admission_date:
            raise ValueError("Discharge date cannot be before admission date")
        if self.admission_date and self.admission_date < self.incident_date:
            raise ValueError("Admission date cannot be before the incident date")
        return self


class AssignIn(ApiModel):
    officer_id: uuid.UUID | None = None


class InfoRequestIn(ApiModel):
    message: str = Field(min_length=5, max_length=2000)


class RespondIn(ApiModel):
    response: str = Field(min_length=2, max_length=2000)
    document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)


class DecisionIn(ApiModel):
    decision: str = Field(pattern="^(APPROVE|REJECT)$")
    approved_amount: Decimal | None = Field(None, ge=0, max_digits=14, decimal_places=2)
    reason: str | None = Field(None, max_length=2000)


class SettlementIn(ApiModel):
    reference_no: str = Field(min_length=4, max_length=100)
    settled_on: date
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)


class HistoryOut(ApiModel):
    from_status: str | None
    to_status: str
    note: str | None
    actor_role: str | None
    at: datetime


class InfoOut(ApiModel):
    id: uuid.UUID
    message: str
    response: str | None
    document_ids: list[str]
    status: str
    created_at: datetime
    answered_at: datetime | None


class ClaimOut(ApiModel):
    id: uuid.UUID
    claim_no: str
    policy_id: uuid.UUID
    policy_no: str
    customer_id: uuid.UUID
    member_id: str
    member_name: str
    member_relationship: str
    claim_type: str
    incident_date: date
    admission_date: date | None
    discharge_date: date | None
    hospital_name: str
    diagnosis_summary: str
    claimed_amount: Decimal
    approved_amount: Decimal | None
    status: str
    assigned_officer_id: uuid.UUID | None
    decision_reason: str | None
    decided_at: datetime | None
    settlement_reference: str | None
    settled_amount: Decimal | None
    settled_on: date | None
    document_ids: list[str]
    policy_snapshot: dict[str, Any]
    created_at: datetime
    history: list[HistoryOut]
    info_requests: list[InfoOut]


class ClaimSummary(ApiModel):
    id: uuid.UUID
    claim_no: str
    policy_no: str
    customer_id: uuid.UUID
    member_name: str
    claim_type: str
    incident_date: date
    claimed_amount: Decimal
    approved_amount: Decimal | None
    status: str
    assigned_officer_id: uuid.UUID | None
    created_at: datetime


# ---------------------------------------------------------------- AI claim assessment (ADR-019)
class AssessmentOut(ApiModel):
    id: uuid.UUID
    run_no: int
    trigger: str
    status: str
    attempts: int
    error_message: str | None
    mode: str | None
    model: str | None
    prompt_version: str | None
    recommendation: str | None
    recommended_amount: Decimal | None
    confidence: str | None
    reasons: list[dict[str, Any]]
    checks: list[dict[str, Any]]
    deductions: list[dict[str, Any]]
    risk_flags: list[dict[str, Any]]
    documents: list[dict[str, Any]]
    facts: dict[str, Any]
    checklist: dict[str, Any]
    customer_request: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class AssessmentView(ApiModel):
    claim_id: uuid.UUID
    claim_no: str
    ai_enabled: bool
    model_configured: bool
    ocr_enabled: bool
    latest: AssessmentOut | None
    latest_completed: AssessmentOut | None
    ai_recommendation: str | None
    ai_recommended_amount: Decimal | None
    ai_outcome: str | None


class ChecklistItem(ApiModel):
    key: str
    label: str
    hint: str


class ChecklistOut(ApiModel):
    claim_type: str
    required: list[ChecklistItem]
    optional: list[ChecklistItem]
