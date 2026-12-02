from decimal import Decimal

import pytest

from quotation_service.domain import Member, NotEligibleError, calculate, check_eligibility

from .conftest import pricing


def test_individual_base_premium_and_online_discount() -> None:
    r = calculate(pricing(), 500000, [Member("SELF", 30)])
    # 340/lakh x 5 lakh = 1700.00 ; -5% = 1615.00 ; below minimum 2500 -> 2500
    assert r["base_premium"] == Decimal("1700.00")
    assert r["discount_amount"] == Decimal("85.00")
    assert r["net_premium"] == Decimal("2500.00")
    assert r["total_premium"] == Decimal("2500.00")


def test_loadings_and_tax() -> None:
    r = calculate(pricing(tax="18.00"), 1000000, [Member("SELF", 40, smoker=True, pre_existing=True)])
    # base 470 x 10 = 4700; smoker 15% = 705; PED 20% = 940; subtotal 6345; online 5% = 317.25
    # net 6027.75; GST 18% = 1085.00 (1084.995 rounded half-up)
    assert r["base_premium"] == Decimal("4700.00")
    assert r["loading_amount"] == Decimal("1645.00")
    assert r["net_premium"] == Decimal("6027.75")
    assert r["tax_amount"] == Decimal("1085.00")
    assert r["total_premium"] == Decimal("7112.75")
    assert r["rating_version"] == 3


def test_floater_uses_eldest_age_and_member_factor() -> None:
    members = [Member("SELF", 38), Member("SPOUSE", 34), Member("SON", 6)]
    r = calculate(pricing("FAMILY_FLOATER"), 1000000, members)
    assert r["base_premium"] == Decimal("8930.00")  # 470 x 10 x 1.9


@pytest.mark.parametrize(
    ("members", "si", "fragment"),
    [
        ([Member("SELF", 17)], 500000, "Proposer age"),
        ([Member("SELF", 30)], 700000, "Sum insured must be one of"),
        ([Member("SELF", 30), Member("SPOUSE", 29)], 500000, "covers 1 to 1"),
        ([Member("SPOUSE", 30)], 500000, "Exactly one member must be SELF"),
    ],
)
def test_ineligible_cases(members: list[Member], si: int, fragment: str) -> None:
    reasons = check_eligibility(pricing()["plan"], si, members)
    assert any(fragment in r for r in reasons), reasons
    with pytest.raises(NotEligibleError):
        calculate(pricing(), si, members)


def test_floater_child_over_25_not_allowed() -> None:
    reasons = check_eligibility(pricing("FAMILY_FLOATER")["plan"], 500000, [Member("SELF", 50), Member("SON", 27)])
    assert any("children" in r for r in reasons)
