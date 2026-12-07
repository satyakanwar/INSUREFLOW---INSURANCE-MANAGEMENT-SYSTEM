import uuid
from datetime import date, datetime
from typing import Any

from pydantic import Field, field_validator

from insureflow_common.schemas import ApiModel

PHONE = r"^\+?[0-9]{10,15}$"
RELATIONSHIPS = r"^(SPOUSE|SON|DAUGHTER|FATHER|MOTHER|BROTHER|SISTER|OTHER)$"


class AddressIn(ApiModel):
    address_type: str = Field("HOME", pattern="^(HOME|WORK|OTHER)$")
    line1: str = Field(min_length=3, max_length=200)
    line2: str | None = Field(None, max_length=200)
    city: str = Field(min_length=2, max_length=100)
    state: str = Field(min_length=2, max_length=100)
    pincode: str = Field(pattern=r"^[1-9][0-9]{5}$")
    is_primary: bool = False


class AddressOut(AddressIn):
    id: uuid.UUID


class NomineeIn(ApiModel):
    full_name: str = Field(min_length=2, max_length=150)
    relationship: str = Field(pattern=RELATIONSHIPS)
    date_of_birth: date | None = None
    phone: str | None = Field(None, pattern=PHONE)
    share_percent: int = Field(ge=1, le=100)


class NomineeOut(NomineeIn):
    id: uuid.UUID


class FamilyMemberIn(ApiModel):
    full_name: str = Field(min_length=2, max_length=150)
    relationship: str = Field(pattern=RELATIONSHIPS)
    date_of_birth: date
    gender: str | None = Field(None, pattern="^(MALE|FEMALE|OTHER)$")

    @field_validator("date_of_birth")
    @classmethod
    def not_future(cls, v: date) -> date:
        if v > date.today():
            raise ValueError("Date of birth cannot be in the future")
        return v


class FamilyMemberOut(FamilyMemberIn):
    id: uuid.UUID


class ProfileUpdate(ApiModel):
    full_name: str = Field(min_length=2, max_length=150)
    phone: str | None = Field(None, pattern=PHONE)
    date_of_birth: date | None = None
    gender: str | None = Field(None, pattern="^(MALE|FEMALE|OTHER)$")
    occupation: str | None = Field(None, max_length=100)
    annual_income_band: str | None = Field(None, pattern="^(BELOW_5L|5L_10L|10L_25L|ABOVE_25L)$")

    @field_validator("date_of_birth")
    @classmethod
    def adult(cls, v: date | None) -> date | None:
        if v is None:
            return v
        today = date.today()
        age = today.year - v.year - ((today.month, today.day) < (v.month, v.day))
        if age < 18 or age > 100:
            raise ValueError("Proposer must be between 18 and 100 years old")
        return v


class CustomerOut(ApiModel):
    id: uuid.UUID
    email: str
    full_name: str
    phone: str | None
    date_of_birth: date | None
    gender: str | None
    occupation: str | None
    annual_income_band: str | None
    is_active: bool
    kyc_status: str
    kyc_id_type: str | None
    kyc_id_last4: str | None
    kyc_document_ids: list[str]
    kyc_submitted_at: datetime | None
    kyc_rejection_reason: str | None
    kyc_resubmit_message: str | None  # what to fix, from the automatic check (ADR-020)
    profile_complete: bool
    addresses: list[AddressOut]
    nominees: list[NomineeOut]
    family_members: list[FamilyMemberOut]
    created_at: datetime


class CustomerSummary(ApiModel):
    id: uuid.UUID
    email: str
    full_name: str
    phone: str | None
    kyc_status: str
    is_active: bool
    created_at: datetime
    kyc_submitted_at: datetime | None = None
    kyc_ai_recommendation: str | None = None  # staff list only
    kyc_ai_confidence: str | None = None
    kyc_ai_fast_track: bool = False


class KycSubmit(ApiModel):
    id_type: str = Field(pattern="^(AADHAAR|PAN|PASSPORT|VOTER_ID|DRIVING_LICENCE)$")
    id_number_last4: str = Field(pattern=r"^[A-Za-z0-9]{4}$", description="Only the last 4 characters are stored")
    document_ids: list[uuid.UUID] = Field(min_length=1, max_length=5)


class KycReject(ApiModel):
    reason: str = Field(min_length=5, max_length=500)


class KycVerify(ApiModel):
    reason: str | None = Field(None, max_length=500)  # required (>= 5 chars) when overriding the AI check


class KycCheckOut(ApiModel):
    id: uuid.UUID
    run_no: int
    trigger: str
    status: str
    attempts: int
    error_message: str | None
    mode: str | None
    model: str | None
    id_type: str | None
    recommendation: str | None
    confidence: str | None
    fast_track: bool
    reasons: list[dict[str, Any]]
    checks: list[dict[str, Any]]
    risk_flags: list[dict[str, Any]]
    documents: list[dict[str, Any]]
    customer_message: str | None
    created_at: datetime
    completed_at: datetime | None


class KycCheckView(ApiModel):
    customer_id: uuid.UUID
    kyc_status: str
    ai_enabled: bool
    model_configured: bool
    ocr_enabled: bool
    latest: KycCheckOut | None
    latest_completed: KycCheckOut | None
    ai_outcome: str | None


class HistoryOut(ApiModel):
    policy_id: uuid.UUID
    policy_no: str | None
    plan_name: str | None
    event: str
    occurred_at: datetime


class ContactOut(ApiModel):
    id: uuid.UUID
    email: str
    full_name: str
    phone: str | None
    date_of_birth: date | None
    kyc_status: str
    is_active: bool
