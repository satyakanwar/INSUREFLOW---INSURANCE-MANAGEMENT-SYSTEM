import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import JSON, Boolean, CheckConstraint, Date, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from insureflow_common.db import IdMixin, TimestampMixin

from .db import Base

LINES = ("HEALTH", "LIFE", "VEHICLE")
PLAN_TYPES = ("INDIVIDUAL", "FAMILY_FLOATER", "SENIOR_CITIZEN", "CRITICAL_ILLNESS")


class Category(IdMixin, TimestampMixin, Base):
    __tablename__ = "categories"
    __table_args__ = (CheckConstraint(f"line IN {LINES}", name="ck_categories_line"),)
    code: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    line: Mapped[str] = mapped_column(String(20), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Plan(IdMixin, TimestampMixin, Base):
    """An insurance product/plan offered to customers. Line-specific rules live in JSON columns."""

    __tablename__ = "plans"
    __table_args__ = (
        CheckConstraint(f"plan_type IN {PLAN_TYPES}", name="ck_plans_type"),
        CheckConstraint("min_entry_age >= 0 AND max_entry_age >= min_entry_age", name="ck_plans_ages"),
        CheckConstraint("max_members >= 1", name="ck_plans_members"),
    )
    code: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    category_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("categories.id"), index=True, nullable=False)
    line: Mapped[str] = mapped_column(String(20), default="HEALTH", nullable=False)
    plan_type: Mapped[str] = mapped_column(String(30), nullable=False)
    tagline: Mapped[str | None] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, nullable=False)
    min_entry_age: Mapped[int] = mapped_column(Integer, nullable=False)
    max_entry_age: Mapped[int] = mapped_column(Integer, nullable=False)
    min_member_age: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_members: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    policy_term_years: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    sum_insured_options: Mapped[list[int]] = mapped_column(JSON, nullable=False)
    coverage: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    exclusions: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    waiting_periods: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    key_features: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True, nullable=False)
    is_illustrative: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    category: Mapped[Category] = relationship(lazy="joined")
    rating_tables: Mapped[list["RatingTable"]] = relationship(back_populates="plan", order_by="RatingTable.version", lazy="selectin")

    @property
    def active_rating(self) -> "RatingTable | None":
        active = [r for r in self.rating_tables if r.is_active]
        return active[-1] if active else None


class RatingTable(IdMixin, TimestampMixin, Base):
    """Versioned premium rules. Quotes record the version they used, so old quotes stay reproducible."""

    __tablename__ = "rating_tables"
    __table_args__ = (UniqueConstraint("plan_id", "version", name="uq_rating_plan_version"),)
    plan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("plans.id", ondelete="CASCADE"), index=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    age_bands: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)  # [{minAge,maxAge,ratePerLakh}]
    member_factors: Mapped[dict[str, float]] = mapped_column(JSON, nullable=False)  # {"1":1.0,"2":1.6}
    loadings: Mapped[dict[str, float]] = mapped_column(JSON, nullable=False)  # percent, e.g. {"smoker":15}
    discounts: Mapped[dict[str, float]] = mapped_column(JSON, nullable=False)  # percent
    min_premium: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)

    plan: Mapped[Plan] = relationship(back_populates="rating_tables")


class TaxSetting(IdMixin, TimestampMixin, Base):
    """Dated tax rates. The rate in force on the quote date is applied."""

    __tablename__ = "tax_settings"
    code: Mapped[str] = mapped_column(String(20), nullable=False)
    line: Mapped[str] = mapped_column(String(20), default="HEALTH", nullable=False)
    rate_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
