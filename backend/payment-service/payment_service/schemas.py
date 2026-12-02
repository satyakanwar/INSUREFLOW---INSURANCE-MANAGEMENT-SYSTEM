import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import Field

from insureflow_common.schemas import ApiModel


class PaymentCreate(ApiModel):
    purpose: str = Field(pattern="^(NEW_POLICY|RENEWAL)$")
    reference_id: uuid.UUID


class VerifyRequest(ApiModel):
    provider_payment_id: str = Field(min_length=3, max_length=100)
    signature: str = Field(min_length=10, max_length=200)


class MockCompleteRequest(ApiModel):
    outcome: str = Field(pattern="^(SUCCESS|FAILURE)$")


class RefundIn(ApiModel):
    payment_id: uuid.UUID
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    reason: str = Field(min_length=5, max_length=500)


class RefundOut(ApiModel):
    id: uuid.UUID
    refund_no: str
    payment_id: uuid.UUID
    amount: Decimal
    reason: str
    source: str
    status: str
    created_at: datetime


class PaymentOut(ApiModel):
    id: uuid.UUID
    payment_no: str
    customer_id: uuid.UUID
    purpose: str
    reference_id: uuid.UUID
    description: str
    amount: Decimal
    refunded_amount: Decimal
    currency: str
    status: str
    provider: str
    provider_order_id: str
    provider_payment_id: str | None
    failure_reason: str | None
    verified_at: datetime | None
    created_at: datetime
    refunds: list[RefundOut]
    checkout: dict[str, Any] | None = None
