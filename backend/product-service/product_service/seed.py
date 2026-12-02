"""Seed synthetic health plans. Premium figures are ILLUSTRATIVE ONLY - not insurer-approved rates.

python -m product_service.seed
"""

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from insureflow_common.db import Database

from .config import Settings
from .models import Category, Plan, TaxSetting
from .schemas import RatingTableIn
from .service import ProductService

COMMON_COVER = [
    {
        "name": "In-patient hospitalisation",
        "description": "Room, nursing, ICU, surgeon and medicine costs for stays over 24 hours",
        "limit": "Up to sum insured",
    },
    {
        "name": "Pre & post hospitalisation",
        "description": "Related medical expenses 30 days before and 60 days after admission",
        "limit": "Up to sum insured",
    },
    {
        "name": "Day-care procedures",
        "description": "Listed treatments that need less than 24 hours in hospital",
        "limit": "Up to sum insured",
    },
    {"name": "Ambulance", "description": "Road ambulance to the nearest suitable hospital", "limit": "Rs 2,000 per admission"},
]
STD_EXCLUSIONS = [
    "Cosmetic or aesthetic treatment",
    "Self-inflicted injury",
    "Treatment outside India",
    "Experimental or unproven treatment",
    "Expenses during the initial 30-day waiting period (except accidents)",
]
STD_WAITING = [
    {"condition": "Initial waiting period (illness)", "months": 1},
    {"condition": "Specified illnesses (e.g. cataract, hernia)", "months": 24},
    {"condition": "Pre-existing diseases", "months": 36},
]

PLANS = [
    dict(
        code="IND-HLT-01",
        name="CareFirst Individual",
        plan_type="INDIVIDUAL",
        tagline="Comprehensive cover for one adult",
        description="Individual health insurance covering hospitalisation, day-care and pre/post hospital expenses for one insured adult.",
        min_entry_age=18,
        max_entry_age=65,
        min_member_age=18,
        max_members=1,
        sum_insured_options=[300000, 500000, 1000000, 2500000],
        coverage=COMMON_COVER,
        exclusions=STD_EXCLUSIONS,
        waiting_periods=STD_WAITING,
        key_features=["Lifelong renewability", "No room-rent capping", "Free annual health check-up"],
        rating=dict(
            age_bands=[(18, 25, 280), (26, 35, 340), (36, 45, 470), (46, 55, 780), (56, 65, 1250)],
            member_factors={"1": 1.0},
            loadings={"smoker": 15, "preExisting": 20},
            discounts={"online": 5},
            min_premium=2500,
        ),
    ),
    dict(
        code="FAM-FLT-01",
        name="FamilyShield Floater",
        plan_type="FAMILY_FLOATER",
        tagline="One sum insured shared by the whole family",
        description="Family floater plan: a single sum insured shared by the proposer, spouse, dependent children and parents (up to 6 members).",
        min_entry_age=18,
        max_entry_age=65,
        min_member_age=0,
        max_members=6,
        sum_insured_options=[500000, 1000000, 2000000],
        coverage=[
            *COMMON_COVER,
            {"name": "Maternity", "description": "Normal and caesarean delivery after waiting period", "limit": "Rs 50,000"},
        ],
        exclusions=STD_EXCLUSIONS,
        waiting_periods=[*STD_WAITING, {"condition": "Maternity", "months": 24}],
        key_features=["Covers up to 6 members", "Newborn cover from day 91", "Restore benefit once a year"],
        rating=dict(
            age_bands=[(0, 25, 300), (26, 35, 360), (36, 45, 500), (46, 55, 820), (56, 65, 1300)],
            member_factors={"1": 1.0, "2": 1.6, "3": 1.9, "4": 2.15, "5": 2.4, "6": 2.6},
            loadings={"smoker": 10, "preExisting": 15},
            discounts={"online": 5},
            min_premium=5000,
        ),
    ),
    dict(
        code="SNR-HLT-01",
        name="SilverCare Senior",
        plan_type="SENIOR_CITIZEN",
        tagline="Health cover designed for ages 60-80",
        description="Health insurance for senior citizens aged 60 to 80, individually or as a couple, with shorter pre-existing disease waiting.",
        min_entry_age=60,
        max_entry_age=80,
        min_member_age=60,
        max_members=2,
        sum_insured_options=[300000, 500000, 1000000],
        coverage=[
            *COMMON_COVER,
            {
                "name": "Domiciliary treatment",
                "description": "Treatment at home when hospital admission is not possible",
                "limit": "10% of sum insured",
            },
        ],
        exclusions=STD_EXCLUSIONS,
        waiting_periods=[
            {"condition": "Initial waiting period (illness)", "months": 1},
            {"condition": "Pre-existing diseases", "months": 12},
        ],
        key_features=["Entry up to age 80", "Pre-existing diseases after 12 months", "20% co-payment"],
        rating=dict(
            age_bands=[(60, 65, 1900), (66, 70, 2400), (71, 75, 3000), (76, 80, 3700)],
            member_factors={"1": 1.0, "2": 1.8},
            loadings={"smoker": 20, "preExisting": 25},
            discounts={"online": 5},
            min_premium=12000,
        ),
    ),
    dict(
        code="CI-PLN-01",
        name="CriticalGuard Lump Sum",
        plan_type="CRITICAL_ILLNESS",
        tagline="Lump-sum payout on diagnosis",
        description="Pays the full sum insured as a lump sum on first diagnosis of any of 20 listed critical illnesses, after a 90-day waiting period.",
        min_entry_age=18,
        max_entry_age=60,
        min_member_age=18,
        max_members=1,
        sum_insured_options=[500000, 1000000, 2500000],
        coverage=[
            {
                "name": "Lump-sum benefit",
                "description": "100% of sum insured on first diagnosis of a listed illness",
                "limit": "Sum insured",
            },
            {"name": "Second opinion", "description": "Expert medical second opinion", "limit": "Once per policy year"},
        ],
        exclusions=["Illness diagnosed within 90 days of start", "Pre-existing critical illness", "Survival period under 30 days"],
        waiting_periods=[{"condition": "Initial waiting period", "months": 3}],
        key_features=["20 critical illnesses covered", "Payout independent of hospital bills", "Tax benefits as per applicable law"],
        rating=dict(
            age_bands=[(18, 30, 90), (31, 40, 140), (41, 50, 260), (51, 60, 480)],
            member_factors={"1": 1.0},
            loadings={"smoker": 25, "preExisting": 30},
            discounts={"online": 5},
            min_premium=1500,
        ),
    ),
]


def seed(db: Database) -> None:
    with db.session() as s:
        cat = s.scalar(select(Category).where(Category.code == "HEALTH"))
        if cat is None:
            cat = Category(code="HEALTH", name="Health Insurance", line="HEALTH", description="Hospitalisation and critical illness covers")
            s.add(cat)
            s.add_all(
                [
                    Category(code="LIFE", name="Life Insurance", line="LIFE", description="Planned for a future release", is_active=False),
                    Category(
                        code="MOTOR", name="Vehicle Insurance", line="VEHICLE", description="Planned for a future release", is_active=False
                    ),
                ]
            )
            s.flush()
        svc = ProductService(s)
        for spec in PLANS:
            spec = dict(spec)
            rating: dict[str, Any] = spec.pop("rating")  # type: ignore[assignment]
            if s.scalar(select(Plan).where(Plan.code == spec["code"])):
                print(f"exists  {spec['code']}")
                continue
            plan = Plan(**spec, category_id=cat.id, line="HEALTH", is_active=True, is_illustrative=True)
            s.add(plan)
            s.flush()
            svc.add_rating_table(
                None,
                plan.id,
                RatingTableIn(
                    effective_from=date(2026, 1, 1),
                    age_bands=[{"min_age": a, "max_age": b, "rate_per_lakh": r} for a, b, r in rating["age_bands"]],
                    member_factors=rating["member_factors"],
                    loadings=rating["loadings"],
                    discounts=rating["discounts"],
                    min_premium=Decimal(rating["min_premium"]),
                    notes="Synthetic illustrative rates for development. Not insurer-approved.",
                ),
            )
            print(f"created {spec['code']}")
        if not s.scalar(select(TaxSetting)):
            s.add_all(
                [
                    TaxSetting(
                        code="GST",
                        line="HEALTH",
                        rate_percent=Decimal("18.00"),
                        effective_from=date(2017, 7, 1),
                        note="Historical rate before the individual health insurance exemption.",
                    ),
                    TaxSetting(
                        code="GST",
                        line="HEALTH",
                        rate_percent=Decimal("0.00"),
                        effective_from=date(2025, 9, 22),
                        note="Individual health policies (incl. family floater) exempt from GST from 22 Sep 2025 per the Department of "
                        "Financial Services FAQ. Group policies are not covered by this exemption. Verify before production use.",
                    ),
                ]
            )
            print("created tax settings")
        s.commit()


if __name__ == "__main__":
    seed(Database(Settings().database_url))
