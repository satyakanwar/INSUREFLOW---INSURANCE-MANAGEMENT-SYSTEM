from datetime import date
from decimal import Decimal

from policy_service.domain import cancellation_refund, renewal_open, term_end


def test_term_end_is_one_year_minus_a_day() -> None:
    assert term_end(date(2026, 1, 15)) == date(2027, 1, 14)
    assert term_end(date(2028, 2, 29)) == date(2029, 2, 27)


def test_refund_rules() -> None:
    p, s, e = Decimal("12000"), date(2026, 1, 1), date(2026, 12, 31)
    assert cancellation_refund(p, s, e, date(2026, 1, 10), Decimal(0), 30, Decimal("500"))[0] == Decimal("11500.00")
    pro, basis = cancellation_refund(p, s, e, date(2026, 7, 2), Decimal(0), 30, Decimal(0))
    assert pro == Decimal("5983.56") and "Pro-rata" in basis  # 12000 x 182/365 unexpired days
    assert cancellation_refund(p, s, e, date(2026, 3, 1), Decimal("1000"), 30, Decimal(0))[0] == Decimal("0.00")
    assert cancellation_refund(p, None, None, date(2026, 3, 1), Decimal(0), 30, Decimal(0))[0] == Decimal("12000.00")


def test_renewal_window() -> None:
    end = date(2026, 12, 31)
    assert not renewal_open("ACTIVE", end, date(2026, 11, 1), 30)
    assert renewal_open("ACTIVE", end, date(2026, 12, 5), 30)
    assert renewal_open("EXPIRED", end, date(2027, 1, 20), 30)
    assert not renewal_open("CANCELLED", end, date(2026, 12, 5), 30)
