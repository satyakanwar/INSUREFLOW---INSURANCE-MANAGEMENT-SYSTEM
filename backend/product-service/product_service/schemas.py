import uuid
from datetime import date
from decimal import Decimal
from itertools import pairwise

from pydantic import Field, model_validator

from insureflow_common.schemas import ApiModel


class CategoryIn(ApiModel):
    code: str = Field(pattern=r"^[A-Z_]{3,30}$")
    name: str = Field(min_length=2, max_length=100)
    line: str = Field(pattern="^(HEALTH|LIFE|VEHICLE)$")
    description: str | None = None


class CategoryOut(CategoryIn):
    id: uuid.UUID
    is_active: bool


class CoverageItem(ApiModel):
    name: str = Field(min_length=2, max_length=100)
    description: str = Field(max_length=500)
    limit: str | None = Field(None, max_length=100)


class WaitingPeriod(ApiModel):
    condition: str = Field(min_length=2, max_length=150)
    months: int = Field(ge=0, le=72)


class PlanIn(ApiModel):
    code: str = Field(pattern=r"^[A-Z0-9\-]{3,30}$")
    name: str = Field(min_length=3, max_length=150)
    category_id: uuid.UUID
    plan_type: str = Field(pattern="^(INDIVIDUAL|FAMILY_FLOATER|SENIOR_CITIZEN|CRITICAL_ILLNESS)$")
    tagline: str | None = Field(None, max_length=200)
    description: str = Field(min_length=10)
    min_entry_age: int = Field(ge=0, le=100)
    max_entry_age: int = Field(ge=0, le=100)
    min_member_age: int = Field(0, ge=0, le=100)
    max_members: int = Field(ge=1, le=10)
    policy_term_years: int = Field(1, ge=1, le=3)
    sum_insured_options: list[int] = Field(min_length=1)
    coverage: list[CoverageItem] = []
    exclusions: list[str] = []
    waiting_periods: list[WaitingPeriod] = []
    key_features: list[str] = []

    @model_validator(mode="after")
    def check(self) -> "PlanIn":
        if self.max_entry_age < self.min_entry_age:
            raise ValueError("maxEntryAge must be >= minEntryAge")
        if any(si < 50_000 or si > 50_000_000 for si in self.sum_insured_options):
            raise ValueError("Sum insured options must be between 50,000 and 5,00,00,000")
        self.sum_insured_options = sorted(set(self.sum_insured_options))
        return self


class AgeBand(ApiModel):
    min_age: int = Field(ge=0, le=120)
    max_age: int = Field(ge=0, le=120)
    rate_per_lakh: Decimal = Field(gt=0, max_digits=10, decimal_places=2)


class RatingTableIn(ApiModel):
    effective_from: date
    age_bands: list[AgeBand] = Field(min_length=1)
    member_factors: dict[str, float]
    loadings: dict[str, float] = {}
    discounts: dict[str, float] = {}
    min_premium: Decimal = Field(ge=0, max_digits=14, decimal_places=2)
    notes: str | None = None

    @model_validator(mode="after")
    def check(self) -> "RatingTableIn":
        bands = sorted(self.age_bands, key=lambda b: b.min_age)
        for a, b in pairwise(bands):
            if b.min_age != a.max_age + 1:
                raise ValueError("Age bands must be contiguous and non-overlapping")
        if any(b.max_age < b.min_age for b in bands):
            raise ValueError("Each age band needs maxAge >= minAge")
        if "1" not in self.member_factors or any(v <= 0 for v in self.member_factors.values()):
            raise ValueError("memberFactors must include key '1' and positive values")
        for k, v in {**self.loadings, **self.discounts}.items():
            if not 0 <= v <= 100:
                raise ValueError(f"{k} must be a percentage between 0 and 100")
        self.age_bands = bands
        return self


class RatingTableOut(RatingTableIn):
    id: uuid.UUID
    plan_id: uuid.UUID
    version: int
    is_active: bool


class PlanOut(ApiModel):
    id: uuid.UUID
    code: str
    name: str
    category_id: uuid.UUID
    category_name: str
    line: str
    plan_type: str
    tagline: str | None
    description: str
    min_entry_age: int
    max_entry_age: int
    min_member_age: int
    max_members: int
    policy_term_years: int
    sum_insured_options: list[int]
    coverage: list[CoverageItem]
    exclusions: list[str]
    waiting_periods: list[WaitingPeriod]
    key_features: list[str]
    is_active: bool
    is_illustrative: bool
    starting_premium_hint: Decimal | None = None


class TaxSettingIn(ApiModel):
    code: str = Field("GST", pattern="^[A-Z_]{2,20}$")
    line: str = Field("HEALTH", pattern="^(HEALTH|LIFE|VEHICLE)$")
    rate_percent: Decimal = Field(ge=0, le=100, max_digits=5, decimal_places=2)
    effective_from: date
    note: str | None = None


class TaxSettingOut(TaxSettingIn):
    id: uuid.UUID


class PricingOut(ApiModel):
    plan: PlanOut
    rating: RatingTableOut
    tax_rate_percent: Decimal
    tax_code: str
