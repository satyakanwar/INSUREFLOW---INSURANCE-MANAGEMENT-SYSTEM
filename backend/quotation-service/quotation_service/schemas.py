import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import Field

from insureflow_common.schemas import ApiModel


class MemberIn(ApiModel):
    relationship: str = Field(pattern="^(SELF|SPOUSE|SON|DAUGHTER|FATHER|MOTHER)$")
    age: int = Field(ge=0, le=100)
    smoker: bool = False
    pre_existing: bool = False


class QuoteRequest(ApiModel):
    plan_id: uuid.UUID
    sum_insured: int = Field(gt=0)
    members: list[MemberIn] = Field(min_length=1, max_length=10)


class RenewalQuoteRequest(ApiModel):
    policy_id: uuid.UUID


class BreakdownLine(ApiModel):
    label: str
    amount: Decimal


class Estimate(ApiModel):
    plan_id: uuid.UUID
    plan_name: str
    sum_insured: int
    members: list[MemberIn]
    rating_version: int
    breakdown: list[BreakdownLine]
    base_premium: Decimal
    loading_amount: Decimal
    discount_amount: Decimal
    net_premium: Decimal
    tax_code: str
    tax_rate: Decimal
    tax_amount: Decimal
    total_premium: Decimal
    illustrative: bool = True


class QuoteOut(Estimate):
    id: uuid.UUID
    quote_no: str
    customer_id: uuid.UUID
    plan_code: str
    plan_type: str
    line: str
    purpose: str
    policy_id: uuid.UUID | None
    status: str
    valid_until: datetime
    created_at: datetime


class UseQuote(ApiModel):
    reference_id: uuid.UUID
