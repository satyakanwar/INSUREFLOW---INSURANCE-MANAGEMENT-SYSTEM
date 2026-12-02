"""Pure policy rules: term dates, refunds, renewal window. No I/O."""

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")


def add_years(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 29 Feb
        return d.replace(year=d.year + years, day=28)


def term_end(start: date, years: int = 1) -> date:
    return add_years(start, years) - timedelta(days=1)


def age_on(dob: date, on: date) -> int:
    return on.year - dob.year - ((on.month, on.day) < (dob.month, dob.day))


def cancellation_refund(
    premium: Decimal, start: date | None, end: date | None, today: date, claims_paid: Decimal, free_look_days: int, charge: Decimal
) -> tuple[Decimal, str]:
    """BR-P-07: free look -> full refund minus charges; later -> pro-rata on unexpired days if no claim; else nil."""
    if start is None or end is None or today < start:
        return premium.quantize(CENT), "Policy not yet started: full refund"
    if claims_paid > 0:
        return Decimal("0.00"), "A claim has been approved on this term: no refund"
    if (today - start).days < free_look_days:
        return max(Decimal(0), premium - charge).quantize(CENT, ROUND_HALF_UP), f"Within {free_look_days}-day free-look period"
    total_days = (end - start).days + 1
    unexpired = max(0, (end - today).days)
    return (premium * Decimal(unexpired) / Decimal(total_days)).quantize(CENT, ROUND_HALF_UP), f"Pro-rata for {unexpired} unexpired days"


def renewal_open(status: str, end: date | None, today: date, window_days: int) -> bool:
    if end is None or status not in {"ACTIVE", "EXPIRED"}:
        return False
    days_left = (end - today).days
    return -30 <= days_left <= window_days  # open from the window until 30 days after expiry (grace)
