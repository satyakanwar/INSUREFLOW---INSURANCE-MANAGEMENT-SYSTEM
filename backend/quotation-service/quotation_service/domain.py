"""Premium calculation: pure, deterministic, documented. All money is Decimal, rounded half-up to paise.

Formula (see specs/business-rules.md BR-Q-*):
  base      = rate_per_lakh(eldest member age) x (sum insured / 1,00,000) x member_factor[number of members]
  share     = base / number of members
  loadings  = sum over members of share x (smoker% if smoker) + share x (preExisting% if pre-existing)
  discount  = (base + loadings) x online%
  net       = max(min_premium, base + loadings - discount)
  tax       = net x tax rate in force (dated setting from Product Service)
  total     = net + tax
"""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from insureflow_common.errors import AppError

CENT = Decimal("0.01")
CHILD_MAX_AGE = 25
ALLOWED_RELATIONS = {
    "INDIVIDUAL": {"SELF"},
    "CRITICAL_ILLNESS": {"SELF"},
    "SENIOR_CITIZEN": {"SELF", "SPOUSE"},
    "FAMILY_FLOATER": {"SELF", "SPOUSE", "SON", "DAUGHTER", "FATHER", "MOTHER"},
}


class NotEligibleError(AppError):
    status_code = 422
    code = "NOT_ELIGIBLE"


@dataclass(frozen=True)
class Member:
    relationship: str
    age: int
    smoker: bool = False
    pre_existing: bool = False


def money(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def age_on(dob: date, on: date) -> int:
    return on.year - dob.year - ((on.month, on.day) < (dob.month, dob.day))


def check_eligibility(plan: dict[str, Any], sum_insured: int, members: list[Member]) -> list[str]:
    """Return a list of human-readable reasons; empty means eligible."""
    reasons: list[str] = []
    if sum_insured not in plan["sumInsuredOptions"]:
        reasons.append(f"Sum insured must be one of {', '.join(f'{x:,}' for x in plan['sumInsuredOptions'])}")
    if not 1 <= len(members) <= plan["maxMembers"]:
        reasons.append(f"This plan covers 1 to {plan['maxMembers']} member(s)")
    selves = [m for m in members if m.relationship == "SELF"]
    if len(selves) != 1:
        reasons.append("Exactly one member must be SELF (the proposer)")
    allowed = ALLOWED_RELATIONS.get(plan["planType"], {"SELF"})
    bad = sorted({m.relationship for m in members} - allowed)
    if bad:
        reasons.append(f"Relationships not allowed on this plan: {', '.join(bad)}")
    if sum(1 for m in members if m.relationship == "SPOUSE") > 1:
        reasons.append("Only one spouse can be covered")
    for m in members:
        if m.relationship == "SELF" and not plan["minEntryAge"] <= m.age <= plan["maxEntryAge"]:
            reasons.append(f"Proposer age must be {plan['minEntryAge']}-{plan['maxEntryAge']} (given {m.age})")
        elif m.relationship != "SELF" and not plan["minMemberAge"] <= m.age <= plan["maxEntryAge"]:
            reasons.append(f"{m.relationship.title()} age must be {plan['minMemberAge']}-{plan['maxEntryAge']} (given {m.age})")
        if m.relationship in {"SON", "DAUGHTER"} and m.age > CHILD_MAX_AGE:
            reasons.append(f"Dependent children must be {CHILD_MAX_AGE} or younger")
    return reasons


def _rate(age_bands: list[dict[str, Any]], age: int) -> Decimal:
    for b in age_bands:
        if b["minAge"] <= age <= b["maxAge"]:
            return Decimal(str(b["ratePerLakh"]))
    raise NotEligibleError(f"No premium rate is configured for age {age}")


def calculate(pricing: dict[str, Any], sum_insured: int, members: list[Member], online: bool = True) -> dict[str, Any]:
    plan, rating = pricing["plan"], pricing["rating"]
    reasons = check_eligibility(plan, sum_insured, members)
    if reasons:
        raise NotEligibleError("Not eligible for this plan", details=reasons)
    n = len(members)
    factor = Decimal(str(rating["memberFactors"].get(str(n), 0)))
    if factor <= 0:
        raise NotEligibleError(f"No member factor configured for {n} members")
    eldest = max(m.age for m in members)
    si_lakh = Decimal(sum_insured) / Decimal(100_000)
    rate = _rate(rating["ageBands"], eldest)
    base = money(rate * si_lakh * factor)
    share = base / n
    lines: list[dict[str, Any]] = [
        {"label": f"Base premium (age {eldest}, {n} member{'s' if n > 1 else ''}, rate {rate}/lakh x{factor})", "amount": base}
    ]
    loading_total = Decimal(0)
    loadings = rating.get("loadings", {})
    for i, m in enumerate(members, 1):
        for flag, key, label in ((m.smoker, "smoker", "Smoker loading"), (m.pre_existing, "preExisting", "Pre-existing condition loading")):
            pct = Decimal(str(loadings.get(key, 0)))
            if flag and pct:
                amt = money(share * pct / 100)
                loading_total += amt
                lines.append({"label": f"{label} {pct}% (member {i}, {m.relationship.title()})", "amount": amt})
    subtotal = base + loading_total
    discount = Decimal(0)
    online_pct = Decimal(str(rating.get("discounts", {}).get("online", 0)))
    if online and online_pct:
        discount = money(subtotal * online_pct / 100)
        lines.append({"label": f"Online purchase discount {online_pct}%", "amount": -discount})
    net = subtotal - discount
    min_premium = Decimal(str(rating["minPremium"]))
    if net < min_premium:
        lines.append({"label": "Adjustment to minimum premium", "amount": money(min_premium - net)})
        net = min_premium
    net = money(net)
    tax_rate = Decimal(str(pricing["taxRatePercent"]))
    tax = money(net * tax_rate / 100)
    lines.append({"label": f"{pricing['taxCode']} @ {tax_rate}%", "amount": tax})
    return {
        "base_premium": base,
        "loading_amount": money(loading_total),
        "discount_amount": discount,
        "net_premium": net,
        "tax_code": pricing["taxCode"],
        "tax_rate": tax_rate,
        "tax_amount": tax,
        "total_premium": money(net + tax),
        "rating_version": rating["version"],
        "lines": [{"label": ln["label"], "amount": str(money(ln["amount"]))} for ln in lines],
    }
